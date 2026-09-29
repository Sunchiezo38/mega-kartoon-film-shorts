import numpy as np


def beat_map(stereo,rate=48000):
    """Conservative spectral-flux autocorrelation; null when pulses are weak."""
    mono=stereo.mean(axis=1)[::4]
    rate=rate/4
    if len(mono)<rate*6:return {"measured_bpm":None,"beat_confidence":0,"beats":[]}
    windows=np.lib.stride_tricks.sliding_window_view(mono,512)[::128]
    magnitude=np.abs(np.fft.rfft(windows*np.hanning(512),axis=1))
    flux=np.maximum(0,np.diff(np.log1p(magnitude),axis=0)).sum(axis=1)
    flux=np.maximum(0,flux-np.median(flux))
    ac=np.correlate(flux,flux,mode="full")[len(flux)-1:]
    if ac[0]<1e-9:return {"measured_bpm":None,"beat_confidence":0,"beats":[]}
    fps=rate/128
    lo=round(fps*60/180);hi=round(fps*60/55)
    lag=lo+int(np.argmax(ac[lo:hi]))
    confidence=float(ac[lag]/ac[0])
    if confidence<.24:return {"measured_bpm":None,"beat_confidence":round(confidence,3),"beats":[]}
    phase=max(range(lag),key=lambda p:flux[p::lag].sum())
    return {"measured_bpm":round(60*fps/lag,2),"beat_confidence":round(confidence,3),
            "beats":[round(i/fps,3) for i in range(phase,len(flux),lag)],
            "method":"spectral_flux_autocorrelation; estimated grid, manual listening required"}
