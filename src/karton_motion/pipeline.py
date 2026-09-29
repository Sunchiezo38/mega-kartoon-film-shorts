from .motion.preview import motion_preview


def execute(command, config, args):
    if command=="motion-preview":
        variant="motion"
        if args.template:
            config.campaign.template=args.template
            variant="motion-"+args.template
        if args.telegram:
            config.campaign.offer="Карта прямо в Telegram"
            variant+="-telegram"
        return motion_preview(config,args.at,variant)
    if command=="analyze":
        if config.editing.mode=="manual":
            from .editorial.prepare import analyze
            return analyze(config)
        from .editorial.planner import analyze
        return analyze(config)
    if command=="plan":
        if config.editing.mode=="manual":
            from .editorial.prepare import make_plans
            return make_plans(config)
        from .editorial.planner import make_plans
        return make_plans(config)
    if command=="privacy-plan":
        from .framing.privacy import propose_masks
        return propose_masks(config)
    if command=="render":
        from .render.compositor import render_reel
        if args.telegram:config.campaign.offer="Карта прямо в Telegram"
        return render_reel(config,args.reel,args.production,"telegram" if args.telegram else None)
    if command=="qa":
        from .qa.technical import check
        suffix="-telegram" if args.telegram else ""
        result=check(config.work_dir/f"previews/reels/reel-{args.reel:02d}{suffix}/video.mp4")
        if not result["technical_pass"]:
            raise ValueError("Технические проверки не пройдены, см. qa_report.json")
        return result
    raise ValueError("Модуль ещё не подключён: " + command)
