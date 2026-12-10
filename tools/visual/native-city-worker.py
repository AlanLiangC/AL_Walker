"""Serve native CityNav city captures over the photo worker protocol."""
import json
import os
from pathlib import Path
import sys

from native_city import NativeCity


def reply(meta,data=b"",depth=b""):
    sys.stdout.buffer.write(("CITYNAV "+json.dumps(meta,separators=(",",":"))+"\n").encode())
    if data:sys.stdout.buffer.write(data)
    if depth:sys.stdout.buffer.write(depth)
    sys.stdout.buffer.flush()


def main():
    city=NativeCity(Path(sys.argv[1]),os.environ.get("CUDA_VISIBLE_DEVICES","3").split(',')[0],
        port=int(os.environ.get("CITYNAV_CARLA_PORT","24561")))
    try:
        reply({"ready":True})
        for line in sys.stdin:
            job=json.loads(line)
            try:
                meta,data,depth=city.capture(job["state"])
                reply({**meta,"id":job["id"],"bytes":len(data),"nativeDepthBytes":len(depth)},data,depth)
            except Exception as error:reply({"id":job["id"],"error":str(error)})
    finally:city.close()


if __name__=="__main__":main()
