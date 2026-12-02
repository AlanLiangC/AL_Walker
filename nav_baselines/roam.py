"""Extract structured ROAM risk labels from a CityNav RGB frame."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time


def load_segmenter(runtime):
    from PIL import Image

    san = runtime / "src/SAN"
    sys.path[:0] = [str(runtime / "san-python"), str(runtime / "src/detectron2"), str(san)]
    # Detectron2 v0.6 imports the Pillow alias removed in Pillow 10.
    if not hasattr(Image, "LINEAR"):
        Image.LINEAR = Image.Resampling.BILINEAR
    import detectron2

    detectron2.__path__.append(str(runtime / "san-python/detectron2"))
    from vlm_nav.models.san_models import create_model

    class ReleasedSAN(create_model()):
        def setup(self, config_file, device=None):
            cfg = super().setup(config_file, device)
            cfg.defrost()
            # The released SAN checkpoint already contains the frozen CLIP encoder.
            cfg.MODEL.SAN.CLIP_PRETRAINED_NAME = ""
            cfg.OUTPUT_DIR = ""
            cfg.freeze()
            return cfg

    return ReleasedSAN(str(san / "configs/san_clip_vit_res4_coco.yaml"),
                       str(runtime / "checkpoints/roam-san/san_vit_b_16.pth"))


def load_agent(runtime, vlm_model):
    from vlm_nav import VLMNavAgent

    prompts = runtime / "src/ROAM/vlm_nav/config/prompts.yaml"
    return VLMNavAgent(str(prompts), "nature_hiking", vlm_model=vlm_model,
                       segmentation_model="api", max_output_tokens=1400, max_retries=1)


def semantic_layers(agent, segmenter, image, labels):
    import numpy as np

    processor = agent.semantic_label_processor
    processor.semantic_model = {"name": "SAN", "model": segmenter}
    layers, names = processor.process(agent.convert_image_to_pil_format(image),
                                      dict(labels), agent.prompt_generator.get_default_values())
    values = layers.detach().cpu().numpy()
    if not np.isfinite(values).all() or values.shape[0] != len(names):
        raise RuntimeError("ROAM returned invalid semantic map layers")
    return names, values


def dense_map(runtime, agent, image, labels, destination):
    import numpy as np

    names, values = semantic_layers(agent, load_segmenter(runtime), str(image), labels)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as output:
        np.savez_compressed(output, **dict(zip(names, values)))
    return {"filename": str(destination), "layers": names, "shape": list(values.shape)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dense-map", type=Path, help="Save the original SAN and ROAM semantic layers to an NPZ")
    parser.add_argument("--vlm-model", default="gpt-roam-qwen",
                        help="Served model name with ROAM's OpenAI-compatible gpt- prefix")
    args = parser.parse_args()
    if not args.vlm_model.startswith("gpt-"):
        parser.error("Use a served model name starting with gpt- for the local Responses API")
    if args.output.exists():
        parser.error(f"{args.output} already exists")
    if args.dense_map and args.dense_map.exists():
        parser.error(f"{args.dense_map} already exists")
    if not args.image.is_file():
        parser.error(f"Missing RGB image {args.image}")

    runtime = Path(os.environ["CITYNAV_EDEN_ROOT"]) / "baselines"
    agent = load_agent(runtime, args.vlm_model)
    start = time.perf_counter()
    labels, raw = agent.analyze(str(args.image), return_response=True)
    if not labels or raw is None:
        raise RuntimeError("ROAM returned no structured risk labels")
    payload = {"image": str(args.image), "served_model": args.vlm_model,
               "wall_s": round(time.perf_counter() - start, 2), "labels": labels, "raw": raw}
    if args.dense_map:
        payload["dense_map"] = dense_map(runtime, agent, args.image, labels, args.dense_map)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as output:
        json.dump(payload, output, indent=2, ensure_ascii=False, allow_nan=False)
        output.write("\n")
    print(args.output)


if __name__ == "__main__":
    main()
