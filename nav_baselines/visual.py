"""Adapter for the official GNM, ViNT, and NoMaD ImageGoal checkpoints."""
from __future__ import annotations

from collections import deque
from pathlib import Path
import sys

import numpy as np
from PIL import Image
import yaml

from nav_baselines.classic import command, track_waypoint


class VisualNavigation:
    def __init__(self, method: str, runtime: Path, goal_paths, device: str, seed: int):
        import torch
        from torchvision.transforms import Normalize, ToTensor

        source = runtime / "src/visualnav-transformer/train"
        sys.path.insert(0, str(source))
        sys.path.insert(0, str(runtime / "src/diffusion_policy"))
        checkpoint = runtime / "checkpoints" / f"{method}.pth"
        if not checkpoint.is_file():
            raise FileNotFoundError(f"Expected official {method} checkpoint at {checkpoint}")
        self.torch = torch
        self.config = yaml.safe_load((source / "config" / f"{method}.yaml").read_text())
        self.device = torch.device(device)
        self.generator = torch.Generator(device=self.device).manual_seed(seed)
        self.normalize = Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])
        self.to_tensor = ToTensor()
        self.context = deque(maxlen=self.config["context_size"] + 1)
        self.goals = []
        for path in goal_paths:
            with Image.open(path) as goal:
                self.goals.append(self._image(goal.convert("RGB")))
        self.nearest = 0
        self.next_sample = 0.0
        self.waypoint = None
        self.last_prediction = None
        self.method = method

        # The publisher's GNM and ViNT checkpoints contain a serialized model object.
        # Load only these installed upstream artifacts from the baseline runtime.
        if method != "nomad":
            payload = torch.load(checkpoint, map_location="cpu", weights_only=False)
            model = payload["model"] if isinstance(payload, dict) else payload
            model = getattr(model, "module", model)
            if method == "vint":
                from vint_train.models.vint.vint import ViNT

                # Rebuild legacy TransformerEncoder layers with the installed Torch implementation.
                cfg = self.config
                installed_model = ViNT(
                    context_size=cfg["context_size"], len_traj_pred=cfg["len_traj_pred"],
                    learn_angle=cfg["learn_angle"], obs_encoder=cfg["obs_encoder"],
                    obs_encoding_size=cfg["obs_encoding_size"], late_fusion=cfg["late_fusion"],
                    mha_num_attention_heads=cfg["mha_num_attention_heads"],
                    mha_num_attention_layers=cfg["mha_num_attention_layers"],
                    mha_ff_dim_factor=cfg["mha_ff_dim_factor"],
                )
                installed_model.load_state_dict(model.state_dict())
                model = installed_model
            self.model = model.to(self.device).eval()
            return

        from diffusers.schedulers.scheduling_ddpm import DDPMScheduler
        from diffusion_policy.model.diffusion.conditional_unet1d import ConditionalUnet1D
        from vint_train.models.nomad.nomad import DenseNetwork, NoMaD
        from vint_train.models.nomad.nomad_vint import NoMaD_ViNT, replace_bn_with_gn

        cfg = self.config
        encoder = NoMaD_ViNT(
            obs_encoding_size=cfg["encoding_size"], context_size=cfg["context_size"],
            mha_num_attention_heads=cfg["mha_num_attention_heads"],
            mha_num_attention_layers=cfg["mha_num_attention_layers"],
            mha_ff_dim_factor=cfg["mha_ff_dim_factor"],
        )
        self.model = NoMaD(
            vision_encoder=replace_bn_with_gn(encoder),
            noise_pred_net=ConditionalUnet1D(
                input_dim=2, global_cond_dim=cfg["encoding_size"], down_dims=cfg["down_dims"],
                cond_predict_scale=cfg["cond_predict_scale"],
            ),
            dist_pred_net=DenseNetwork(embedding_dim=cfg["encoding_size"]),
        )
        self.model.load_state_dict(torch.load(checkpoint, map_location="cpu", weights_only=True))
        self.model.to(self.device).eval()
        self.scheduler = DDPMScheduler(
            num_train_timesteps=cfg["num_diffusion_iters"], beta_schedule="squaredcos_cap_v2",
            clip_sample=True, prediction_type="epsilon",
        )
        action_stats = yaml.safe_load((source / "vint_train/data/data_config.yaml").read_text())["action_stats"]
        self.delta_min = torch.tensor(action_stats["min"], device=self.device)
        self.delta_max = torch.tensor(action_stats["max"], device=self.device)

    def reset_episode(self, *, seed=0, goal_images=None, **_):
        self.generator = self.torch.Generator(device=self.device).manual_seed(int(seed))
        self.context.clear()
        if goal_images is not None:
            self.goals = []
            for path in goal_images:
                with Image.open(path) as goal:
                    self.goals.append(self._image(goal.convert("RGB")))
        self.nearest = 0
        self.next_sample = 0.0
        self.waypoint = None
        self.last_prediction = None

    def reset(self, **kwargs):
        return self.reset_episode(**kwargs)

    def _image(self, rgb):
        size = tuple(self.config["image_size"])
        return self.normalize(self.to_tensor(rgb.resize(size))).to(self.device)

    def _predict(self):
        torch = self.torch
        stack = torch.cat(tuple(self.context)).unsqueeze(0)
        first = max(0, self.nearest - 2)
        goals = torch.stack(self.goals[first:self.nearest + 3])
        frames = stack.expand(len(goals), -1, -1, -1)
        with torch.inference_mode():
            if self.method == "nomad":
                conditioning = self.model(
                    "vision_encoder", obs_img=frames, goal_img=goals,
                    input_goal_mask=torch.zeros(len(goals), dtype=torch.long, device=self.device),
                )
                distances = self.model("dist_pred_net", obsgoal_cond=conditioning)
            else:
                distances, paths = self.model(frames, goals)
            closest = int(distances.argmin().item())
            target = min(closest + int(distances.reshape(-1)[closest].item() < 3.0), len(goals) - 1)
            self.nearest = first + target
            if self.method == "nomad":
                sample = torch.randn(
                    (1, self.config["len_traj_pred"], 2), device=self.device, generator=self.generator,
                )
                self.scheduler.set_timesteps(self.config["num_diffusion_iters"], device=self.device)
                for timestep in self.scheduler.timesteps:
                    noise = self.model(
                        "noise_pred_net", sample=sample, timestep=timestep,
                        global_cond=conditioning[target:target + 1],
                    )
                    sample = self.scheduler.step(noise, timestep, sample, generator=self.generator).prev_sample
                delta = (sample + 1) * 0.5 * (self.delta_max - self.delta_min) + self.delta_min
                path = delta.cumsum(dim=1)[0, :, :2]
            else:
                path = paths[target, :, :2]
            if self.config["normalize"]:
                path = path * (0.8 / 4.0)  # Nominal CityNav speed / upstream 4 Hz observation rate.
        point = path[2]
        xy = np.asarray(point.cpu(), dtype=float)
        if not np.isfinite(xy).all():
            raise RuntimeError("ImageGoal navigation returned a non-finite waypoint")
        self.last_prediction = {"waypoint_m": xy.tolist(), "path_m": path.cpu().tolist(),
                                "image_goal": self.nearest + 1,
                                "image_scores": distances.reshape(-1).cpu().tolist()}
        return tuple(xy)

    def act(self, world, obs):
        self.last_prediction = None
        if obs.sim_time + 1e-6 >= self.next_sample:
            if obs.rgb is None:
                raise RuntimeError("ImageGoal navigation requires rendered RGB")
            self.context.append(self._image(Image.fromarray(obs.rgb)))
            self.next_sample += 0.25
            if len(self.context) == self.context.maxlen:
                self.waypoint = self._predict()
        if self.waypoint is None:
            return command(world, 0.0, 0.0)
        return track_waypoint(world, self.waypoint)
