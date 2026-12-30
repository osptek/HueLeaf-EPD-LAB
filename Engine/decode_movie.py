"""Bounded PyAV decoder. Called in a separate process by the Lab motion compiler."""
from fractions import Fraction
from pathlib import Path
import sys

import av
from PIL import Image,ImageOps


def frames(path, count, fps, start):
    # Whitelist local containers. Supplying a file object prevents an uploaded
    # filename from being interpreted as a URL or as an FFmpeg command.
    options={'protocol_whitelist':'file,pipe',
             'format_whitelist':'mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi',
             'enable_drefs':'0','use_absolute_path':'0'}
    with path.open('rb') as stream,av.open(stream,mode='r',options=options) as container:
        if not container.streams.video:
            raise ValueError('视频不包含图像轨道')
        v=container.streams.video[0]
        if not 0 < v.width*v.height <= 25_000_000:
            raise ValueError('视频分辨率超出范围')
        v.thread_count=2
        origin=v.start_time or 0
        if start>0:
            container.seek(origin+int(start/v.time_base),stream=v,backward=True)
        n=0
        rate=v.average_rate or Fraction(30,1)
        for i,frame in enumerate(container.decode(v)):
            if frame.width*frame.height>25_000_000:
                raise ValueError('帧分辨率超出范围')
            now=(frame.pts-origin)*frame.time_base if frame.pts is not None else start+Fraction(i,rate)
            duration=getattr(frame,'duration',0) or 0
            end=now+(duration*frame.time_base if duration>0 else 1/rate)
            if end<=start+Fraction(n,fps):
                continue
            im=frame.to_image().convert('RGB')
            rotation=getattr(frame,'rotation',0)
            if rotation in (90,180,270,-90,-180,-270):
                im=im.rotate(rotation,expand=True)
            im=ImageOps.contain(im,(240,240),method=Image.Resampling.LANCZOS)
            canvas=Image.new('RGB',(240,240),'white')
            canvas.paste(im,((240-im.width)//2,(240-im.height)//2))
            raw=canvas.tobytes()
            while n<count and start+Fraction(n,fps)<end:
                yield raw
                n+=1
            if n>=count:
                return


if __name__=='__main__':
    f=Path(sys.argv[1])
    if (not f.is_absolute() or f.resolve()!=f or f.as_posix().startswith('//')
            or f.suffix.lower() not in ('.mov','.mp4','.m4v','.mkv','.webm','.avi')):
        raise ValueError('仅支持本地视频')
    for pixels in frames(f,int(sys.argv[2]),int(sys.argv[3]),Fraction(sys.argv[4])):
        sys.stdout.buffer.write(pixels)
