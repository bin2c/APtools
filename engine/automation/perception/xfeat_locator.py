"""Optional local XFeat ONNX extractor for landmark relocalization only."""
from functools import lru_cache
import os
import cv2
import numpy as np
from .scene_match import SceneMatcher, scene_mask


class XFeatMatcher(SceneMatcher):
    def __init__(self, path):
        import onnxruntime as ort
        super().__init__(max_features=650, ratio=.81, min_inliers=32, min_matches=32)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        self.mask = cv2.resize(scene_mask(), (480,256), interpolation=cv2.INTER_NEAREST)

    def _match(self, reference_bgr, live_bgr, collect):
        from .scene_match import SceneMatchResult
        m = super()._match(reference_bgr, live_bgr, collect)
        if m.status == "matched" and (m.coverage < .10 or m.inliers < .65*m.matches):
            return SceneMatchResult("insufficient_landmarks", reason="weak_geometry")
        return m

    def _features(self, gray):
        data = cv2.resize(gray,(480,256),interpolation=cv2.INTER_AREA).astype(np.float32)/255.
        feat, logits, weights = self.session.run(None, {"gray":data[None,None]})
        soft = np.exp(logits[0]-logits[0].max(0))
        cells = soft[:64]/soft.sum(0)
        heat = cells.reshape(8,8,32,60).transpose(2,0,3,1).reshape(256,480)
        peaks = cv2.dilate(heat,np.ones((5,5),np.uint8))
        y,x = np.nonzero((heat>=peaks)&(heat>.05)&(self.mask>0))
        if len(x)<self.min_matches:
            return [],None
        reliability = cv2.resize(weights[0,0],(480,256))
        top = np.argsort(-(heat[y,x]*reliability[y,x]))[:self.max_features]
        x,y = x[top],y[top]
        dense = feat[0].transpose(1,2,0)
        dense = dense/np.maximum(np.linalg.norm(dense,axis=2,keepdims=True),1e-8)
        # Grid coordinates follow align_corners=False with normalized pixel positions.
        xx = (x*60/479-.5).astype(np.float32)[:,None]
        yy = (y*32/255-.5).astype(np.float32)[:,None]
        desc = cv2.remap(dense,xx,yy,cv2.INTER_LINEAR)[:,0,:]
        desc /= np.maximum(np.linalg.norm(desc,axis=1,keepdims=True),1e-8)
        return [cv2.KeyPoint(float(i),float(j*270/256),5.) for i,j in zip(x,y)],desc


@lru_cache(maxsize=1)
def get_matcher(path):
    return XFeatMatcher(path)


def recover(reference, before, live, direction):
    from .scene_match import compare_altitude
    path = os.getenv("APTOOLS_XFEAT_MODEL")
    if not path:
        return None
    model = get_matcher(path)
    first = model.match_for_altitude(reference, before)
    second = model.match_for_altitude(reference, live)
    return compare_altitude(first, second, trial_direction=direction)
