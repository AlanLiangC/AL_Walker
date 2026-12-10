"""Wire format for a synchronized color frame and metric depth."""
import json


MEDIA_TYPE = "application/vnd.citynav.rgbd"


def pack_frame(image: bytes, content_type: str, sensors: dict, depth: bytes) -> bytes:
    header = json.dumps(
        {"imageBytes": len(image), "imageType": content_type, "sensors": sensors},
        separators=(",", ":"), allow_nan=False,
    ).encode()
    return b"".join((len(header).to_bytes(4, "big"), header, image, depth))


def unpack_frame(data: bytes) -> tuple[bytes, str, dict, memoryview]:
    size = int.from_bytes(data[:4], "big")
    if not 1 <= size <= 65536 or len(data) < 4 + size:
        raise ValueError("invalid RGB-D packet header")
    header = json.loads(data[4:4 + size])
    sensors = header["sensors"]
    image_size = header["imageBytes"]
    depth_size = sensors["width"] * sensors["height"] * 4
    depth_start = 4 + size + image_size
    if image_size <= 0 or depth_size <= 0 or depth_start + depth_size != len(data):
        raise ValueError("invalid RGB-D packet length")
    return data[4 + size:depth_start], header["imageType"], sensors, memoryview(data)[depth_start:]
