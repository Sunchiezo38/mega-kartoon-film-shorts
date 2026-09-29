"""Small CPU ONNX OCR adapter: DB text regions + CTC Cyrillic/Latin recognition.

Uses explicitly downloaded PaddleOCR/RapidAI ONNX model artifacts. There is no
runtime downloader or dependency on a second OpenCV/Paddle/PyTorch installation.
"""
from __future__ import annotations

from pathlib import Path
import math
import cv2
import numpy as np
import onnxruntime as ort
from ..util import read_json, digest


def ordered_quad(points):
    points = np.asarray(points, dtype=np.float32)
    xsort = points[np.argsort(points[:, 0])]
    left, right = xsort[:2], xsort[2:]
    return np.array([left[np.argmin(left[:,1])], right[np.argmin(right[:,1])],
                     right[np.argmax(right[:,1])], left[np.argmax(left[:,1])]],dtype=np.float32)


class LocalOCR:
    def __init__(self, model_dir: Path, *, threads=4, max_side=1280):
        manifest = read_json(model_dir/"manifest.json")
        if sorted(item.get("filename", "") for item in manifest.get("models", [])) != ["det.onnx", "rec.onnx"]:
            raise ValueError("OCR manifest must describe exactly the detector and recognizer")
        for item in manifest["models"]:
            if item["filename"] not in ("det.onnx", "rec.onnx") or digest(model_dir/item["filename"])!=item["sha256"]:
                raise ValueError("OCR model failed its integrity check")
        options=ort.SessionOptions()
        options.intra_op_num_threads=threads
        options.inter_op_num_threads=1
        options.log_severity_level=3
        self.detector=ort.InferenceSession(str(model_dir/"det.onnx"),sess_options=options,providers=["CPUExecutionProvider"])
        self.recognizer=ort.InferenceSession(str(model_dir/"rec.onnx"),sess_options=options,providers=["CPUExecutionProvider"])
        characters=self.recognizer.get_modelmeta().custom_metadata_map["character"].splitlines()
        self.characters=["",*characters," "]
        self.max_side=max_side
        self.manifest=manifest

    def detect(self, bgr):
        height,width=bgr.shape[:2]
        scale=min(1,self.max_side/max(height,width))
        resized_w=max(32,round(width*scale/32)*32)
        resized_h=max(32,round(height*scale/32)*32)
        image=cv2.resize(bgr,(resized_w,resized_h)).astype(np.float32)/255
        image=(image-np.array([.485,.456,.406],dtype=np.float32))/np.array([.229,.224,.225],dtype=np.float32)
        tensor=image.transpose(2,0,1)[None]
        probability=self.detector.run(None,{self.detector.get_inputs()[0].name:tensor})[0][0,0]
        bitmap=(probability>.3).astype(np.uint8)*255
        contours,_=cv2.findContours(bitmap,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
        results=[]
        for contour in contours[:1000]:
            rectangle=cv2.minAreaRect(contour)
            rw,rh=rectangle[1]
            if min(rw,rh)<3 or rw*rh<20:
                continue
            x,y,w,h=cv2.boundingRect(contour)
            polygon=np.zeros((h,w),dtype=np.uint8)
            cv2.fillPoly(polygon,[contour-np.array([[[x,y]]])],1)
            score=float(cv2.mean(probability[y:y+h,x:x+w],mask=polygon)[0])
            if score<.45:
                continue
            # Conservative expansion includes punctuation and uncertain borders.
            margin=1.5*(rw*rh)/(2*(rw+rh))
            expanded=(rectangle[0],(rw+2*margin,rh+2*margin),rectangle[2])
            box=ordered_quad(cv2.boxPoints(expanded))
            box[:,0]*=width/probability.shape[1]
            box[:,1]*=height/probability.shape[0]
            box[:,0]=np.clip(box[:,0],0,width-1)
            box[:,1]=np.clip(box[:,1],0,height-1)
            results.append((box,score))
        return sorted(results,key=lambda item:(float(item[0][:,1].mean()),float(item[0][:,0].mean())))

    @staticmethod
    def crop(bgr,box):
        tl,tr,br,bl=box
        width=max(4,round(max(np.linalg.norm(tr-tl),np.linalg.norm(br-bl))))
        height=max(4,round(max(np.linalg.norm(bl-tl),np.linalg.norm(br-tr))))
        matrix=cv2.getPerspectiveTransform(box,np.array([[0,0],[width-1,0],[width-1,height-1],[0,height-1]],np.float32))
        cropped=cv2.warpPerspective(bgr,matrix,(width,height),flags=cv2.INTER_CUBIC,borderMode=cv2.BORDER_REPLICATE)
        if height>width*1.5:
            cropped=cv2.rotate(cropped,cv2.ROTATE_90_COUNTERCLOCKWISE)
        return cropped

    def recognize(self,image):
        height,width=image.shape[:2]
        target_h=48
        target_w=min(2048,max(32,math.ceil(target_h*width/height)))
        pixels=cv2.resize(image,(target_w,target_h)).astype(np.float32)/127.5-1
        tensor=pixels.transpose(2,0,1)[None]
        outputs=self.recognizer.run(None,{self.recognizer.get_inputs()[0].name:tensor})[0][0]
        if outputs.shape[-1]!=len(self.characters):
            raise ValueError("OCR character dictionary does not match model output")
        indices=outputs.argmax(axis=1)
        probabilities=outputs.max(axis=1)
        keep=[index for index,char in enumerate(indices) if char!=0 and (index==0 or char!=indices[index-1])]
        text="".join(self.characters[indices[index]] for index in keep)
        confidence=float(np.mean(probabilities[keep])) if keep else 0
        return text,confidence

    def __call__(self,bgr):
        height,width=bgr.shape[:2]
        results=[]
        for quad,det_confidence in self.detect(bgr):
            text,confidence=self.recognize(self.crop(bgr,quad))
            if not text.strip():continue
            x,y=quad.min(axis=0);right,bottom=quad.max(axis=0)
            results.append({"text":text,"confidence":confidence,"detector_confidence":det_confidence,
                            "box":[float(x/width),float(y/height),float((right-x)/width),float((bottom-y)/height)]})
        return results
