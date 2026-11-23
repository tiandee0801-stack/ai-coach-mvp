# 第三方来源和许可

- 训练交互及动作几何参考了 Good-GYM。仓库保留其 MIT 许可。 [Good-GYM 许可](vendor/pivot_mobile/licenses/Good-GYM-MIT.txt)
- 动作参考照片来自 Free Exercise DB，适用 Unlicense。仓库也保留从原照片提取的两张透明图。 [素材来源清单](web/assets/sources.json) · [素材许可](web/assets/LICENSE-exercise-images.txt)
- 可选视觉后端使用 MMPose 的 RTMPose 权重及 YOLOX 人体检测权重。模型文件由运行者单独配置，并遵守来源条款。 [MMPose](https://github.com/open-mmlab/mmpose) · [视觉入口](vendor/pivot_mobile/video_engine/vision.py)
- 本机生成使用 Qwen3-4B-Instruct-2507 的 MLX 4-bit 权重。 [Qwen3 模型](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507) · [MLX 权重](https://huggingface.co/mlx-community/Qwen3-4B-Instruct-2507-4bit)
