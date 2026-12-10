# Risk & Caveat Statement Ledger

> Per `.paper/instructons/system_prompt.md` Rule 1, all potentially risky methodological, comparative, or experimental statements are catalogued transparently here rather than written as defensive hedges inside the manuscript prose.

1. **POIBench Input Modality Difference (Coordinate-Conditioned vs. Name-Only Reference)**:
   - On ABotN-POIBench (163 POI tasks), our unified CoaP policy and the locally reproduced `CityWalker`, `SocialNav`, and `DirectGoal` baselines consume the relative POI entrance coordinate provided by `PoiGoalObservation`, achieving `96.32% SR / 93.79% SPL` (`CoaP`), `97.55%` (`CityWalker`), `95.71%` (`DirectGoal`), and `89.57%` (`SocialNav`).
   - In contrast, the published `ABot-N1` Table 5 reference (`77.3% SR / 72.6% SPL`) navigates from POI text names and three-view RGB without relative coordinates, while our locally reproduced `ViNT` (`53.37%`) uses a single entrance goal image.
   - **Action in Manuscript**: Keep coordinate-conditioned and name/image-conditioned rows explicitly grouped and labeled in `Tab. 3` (`Coord.` vs. `Name-only` / `Image-goal`), and never claim apples-to-apples superiority over `ABot-N1` on POIBench without specifying the input modality.

2. **CityNav v5 500-Test Pending CoaP / DWA / ORCA Evaluation (`task-3656`)**:
   - All 6 neural policies (`full_test_core`), 9 frontier LLMs (`full_test_core_llms`), and 18 VLM runs (`full_test_all_vlms`, 9 paired `vlm-agent` vs. `vlm-skill-agent`) are 100% completed on the 500-episode CityNav v5 `test` split.
   - The `CoaP (0-VLM)`, `DWA`, and `ORCA` full 500-episode `test` runs are currently executing on GPUs 1–3 (`task-3656`, `.eden/results/full_test_coap_classic/`).
   - **Action in Manuscript**: Until `task-3656` finishes, display `--` (`\pend`) in the CityNav 500-test table rows for `CoaP`, `DWA`, and `ORCA`, and pair them with our already-completed CityNav `300-val`, `30-val × 3 tracks` paired evaluation, and Live UE5/CARLA RGB-D benchmarks. Update those three rows immediately once `task-3656` completes.

3. **Upstream SocialNav Checkpoint Weight-Loading Fix**:
   - Our local reproduction of `SocialNav` on ABotN-Bench initially scored `0.0%` due to an upstream `transformers` `from_pretrained` bug that randomly reinitialized 43 action-expert tensors silently. Restoring all 283 action-expert tensors directly from `.safetensors` recovered `70.22% SR` on PointBench Outdoor (matching the published `72.0%` within `1.78%`).
   - **Action in Manuscript**: Report the repaired `70.22%` reproduction cleanly in `Tab. 2` and document the checkpoint-restoration fix concisely in `Appendix C` for reproducibility.

4. **Upstream Semantic Perception Dependency**:
   - CoaP requires zero navigation training data and zero online LLM calls, yet its outdoor flat-surface semantic compliance relies on pretrained off-the-shelf perception backbones (`Mask2Former` trained on `Mapillary Vistas` for 3DGS streetscapes, and `Grounding DINO` for CityNav open-vocabulary detections).
   - **Action in Manuscript**: State this cleanly in `Section 3.2` (perception interface) and `Section 6` (Limitations, `On the one hand`) without defensive phrasing.

5. **3DGS Camera-Sink Reconstruction Artifacts & Sim-to-Real Scope**:
   - A small subset of ABotN-PointBench Outdoor trajectories contain 3DGS reconstruction artifacts (e.g., camera height dipping below ground Gaussian splats) and flat unmarked non-pedestrian paving that lacks physical elevation cues.
   - All closed-loop evaluations are conducted in photorealistic 3DGS reconstructions and physics-based CARLA/UE5 urban simulators rather than physical quadruped hardware in live public traffic.
   - **Action in Manuscript**: Document the real-robot scope concisely in `Section 6` (`On the other hand`) and report the exact `25/225` Outdoor failure taxonomy transparently in `Section 5.5` and `Appendix E`.

6. **ImageGoal Baselines (`ViNT`, `NoMaD`) Reproduction Gap on ABotN-PointBench Outdoor**:
   - Locally reproduced `ViNT` (`38.67%`) and `NoMaD` (`18.67%`) score lower than the published Table 3 numbers (`62.2%` and `56.0%`), whereas `SocialNav` (`70.22% vs. 72.0%`), `CityWalker` (`56.44% vs. 48.9%`), and `GNM` (`44.44% vs. 39.1%`) match or exceed published references.
   - **Action in Manuscript**: Report both reproduced and published Table 3/4 numbers side by side in `Tab. 2` and `Tab. 3` so readers can judge CoaP against the stronger of the two on every baseline.
