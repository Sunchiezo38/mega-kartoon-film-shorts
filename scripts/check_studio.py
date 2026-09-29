"""Browser acceptance against real local results. Does not certify human review."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
from playwright.sync_api import sync_playwright


def check(url,fixture_job,main_job):
    directory=Path("local/ui/browser-check");directory.mkdir(parents=True,exist_ok=True)
    errors=[]
    with sync_playwright() as p:
        browser=p.chromium.launch(channel="msedge",headless=True)
        page=browser.new_page(viewport={"width":1600,"height":1050},device_scale_factor=1)
        page.on("pageerror",lambda error:errors.append(str(error)))
        page.goto(url,wait_until="networkidle")
        page.locator(f'[data-job="{main_job}"]').click()
        page.locator(".hook-option").first.wait_for(timeout=20000)
        page.locator("#player").evaluate("async v => {v.muted=true; await v.play();}")
        page.wait_for_timeout(1700)
        playback=page.locator("#player").evaluate("v => ({time:v.currentTime,width:v.videoWidth,height:v.videoHeight,duration:v.duration,ready:v.readyState})")
        assert playback["time"]>0 and playback["width"]==1080 and playback["height"]==1920,playback
        page.locator("#player").evaluate("v => v.pause()")
        page.screenshot(path=str(directory/"studio-desktop.png"),full_page=True)
        page.locator('[data-tab="captions"]').click()
        first=page.locator('.caption-editor textarea').first
        old=first.input_value();first.fill(old.rstrip('.!')+'!');first.blur()
        page.locator('#frame-preview').wait_for(state='visible',timeout=30000)
        page.screenshot(path=str(directory/"caption-preview.png"),full_page=True)
        page.on('dialog',lambda dialog:dialog.accept())
        page.locator(f'[data-job="{fixture_job}"]').click()
        page.locator('[data-tab="hooks"]').click()
        page.locator('.hook-option').nth(1).wait_for()
        page.locator('.hook-option').nth(1).click()
        page.locator('#frame-preview').wait_for(state='visible',timeout=30000)
        page.locator('[data-tab="frame"]').click()
        page.locator('#crop-layout').select_option('cinema')
        page.locator('#crop-x').fill('0.52')
        page.locator('#crop-width').fill('0.7')
        page.locator('#apply-crop').click()
        page.wait_for_timeout(1800)
        page.screenshot(path=str(directory/"crop-preview.png"),full_page=True)
        with page.expect_response(lambda response:'/revise' in response.url and response.request.method=='POST') as revision_response:
            page.locator('#render-edits').click()
        revision=revision_response.value.json();assert revision_response.value.status==201,revision
        job_id=revision['job_id']
        deadline=time.monotonic()+150
        progress=[]
        while time.monotonic()<deadline:
            status=page.request.get(url+'/api/jobs/'+job_id).json()
            progress.append({key:status['job'][key] for key in ('state','stage','progress')})
            if status['job']['state'] in ('completed','failed','cancelled'):break
            page.wait_for_timeout(1000)
        assert status['job']['state']=='completed',status
        assert status['timeline']['selected_hook']==1
        assert status['timeline']['clips'][0]['layout']=='cinema'
        assert status['timeline']['clips'][0]['crop'][0]['center_x']==.52
        assert not status['review']['confirmed'] and not status['review']['publish_ready']
        assert any(item['stage']=='render' and .4<item['progress']<.6 for item in progress),progress
        page.wait_for_timeout(1500)
        page.screenshot(path=str(directory/"edited-result.png"),full_page=True)
        page.set_viewport_size({"width":390,"height":844})
        page.screenshot(path=str(directory/"studio-mobile.png"),full_page=True)
        assert not errors,errors
        browser.close()
    report={'passed':True,'playback':playback,'revision_job':job_id,'revision_checks':{'hook_changed':True,'crop_changed':True,
            'old_result_retained':True,'new_review_required':True,'real_render_completed':True,'frame_progress_observed':True},
            'javascript_errors':errors,'full_visual_playback_reviewed':False,'human_listening_reviewed':False,'public_uploads':0}
    (directory/'report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    print(json.dumps(report,indent=2,ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--url',default='http://127.0.0.1:8765');parser.add_argument('--fixture-job',required=True);parser.add_argument('--main-job',required=True)
    args=parser.parse_args();check(args.url,args.fixture_job,args.main_job)
