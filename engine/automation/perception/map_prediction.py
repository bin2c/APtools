"""Short horizon constant-velocity model in APTools D8 map pixels. Observation only."""
import math
import numpy as np


class MapPredictor:
    def __init__(self):
        self.state = None
        self.hits = 0

    def update(self, ts, fix, epoch=0):
        if not math.isfinite(ts):
            self.state = None
            return {"mode":"invalid"}
        valid = (fix is not None and fix.ts == ts and fix.region and
                 all(map(math.isfinite,(fix.x,fix.y,fix.confidence))))
        if self.state is not None and (ts<=self.ts or ts-self.seen>.30 or
                                       self.epoch!=epoch or (valid and self.region!=fix.region)):
            self.state = None
        if self.state is None:
            if not valid:
                return {"mode":"lost"}
            self.state = np.array([fix.x,fix.y,0.,0.],dtype=float)
            self.cov = np.diag([1.,1.,1600.,1600.])
            self.seen = self.ts = ts
            self.region,self.epoch,self.hits = fix.region,epoch,1
            return {"mode":"reset"}
        dt = ts-self.ts
        self.ts = ts
        transition = np.eye(4)
        transition[:2,2:] = np.eye(2)*dt
        noise = np.vstack([np.eye(2)*dt**2/2,np.eye(2)*dt])
        self.state = transition @ self.state
        self.cov = transition @ self.cov @ transition.T + (95**2)*noise@noise.T
        mode = "predicted"
        if valid:
            delta = np.array([fix.x,fix.y])-self.state[:2]
            r = np.eye(2)*(.5+1.5*(1-np.clip(fix.confidence,0,1)))**2
            s = self.cov[:2,:2]+r
            if delta @ np.linalg.solve(s,delta) > 25:
                mode = "rejected"
            else:
                gain = np.linalg.solve(s,self.cov[:2]).T
                self.state += gain@delta
                speed = np.linalg.norm(self.state[2:])
                if speed>70:
                    self.state[2:] *= 70/speed
                correction = np.eye(4)
                correction[:,:2] -= gain
                self.cov = correction@self.cov@correction.T+gain@r@gain.T
                self.seen = ts
                self.hits += 1
                mode = "filtered"
        result = dict(mode=mode, ageMs=round((ts-self.seen)*1000,1))
        if self.hits>=3 and ts-self.seen<=.2:
            result.update(x=round(float(self.state[0]),3),y=round(float(self.state[1]),3),
                          speed=round(float(np.linalg.norm(self.state[2:])),3))
        return result
