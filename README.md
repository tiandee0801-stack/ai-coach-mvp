# AI Coach V1.4

AI Coach 是给海外成年用户使用的健身咨询 MVP。用户可以用英文描述当下的训练条件，也可以直接提问。Coach 只补问会影响建议的信息。用户还没确定练什么时，可以先选一个方向，再得到一条附出处的起步建议。咨询在本机处理，同一浏览器可以回看和删除记录。

**V1.4 修复了咨询中途更正器械的场景。** 用户先说想在家练力量，随后补充 “Actually, I don’t have a band. Show me options.”。Coach 会记住力量目标，提供徒手力量和改良俯卧撑两个方向。用户选择后，本机 Qwen 根据该动作的资料给出解释。 [查看修复前后对照](https://tiandee0801-stack.github.io/life-fitness-demo/#v14-comparison) · [查看 V1.3.0 与 V1.4.0 候选版的实测记录](artifacts/standalone-v14-equipment-correction.json)

## 下载并运行

```sh
git clone https://github.com/tiandee0801-stack/ai-coach-mvp.git
cd ai-coach-mvp
```

也可在 GitHub 仓库点击 **Code → Download ZIP**，解压后进入项目目录。使用 Python 3.11 或更新版本即可先体验界面、规则引导和历史管理，无需安装模型。生成带出处的答复需要下方的本机 Qwen。

```sh
python3 -B server.py --rules-only --port 8876
```

浏览器打开 [独立咨询](http://127.0.0.1:8876/consult.html)。已有训练会话入口在 [训练页](http://127.0.0.1:8876/)。

## 启用本机 Qwen

在 Apple Silicon Mac 上，用 Python 3.11 安装依赖并下载已复测的模型版本。模型文件约 2.3 GB，下载后推理在本机运行。 [模型文件](https://huggingface.co/mlx-community/Qwen3-4B-Instruct-2507-4bit/tree/50d427756c6b1b2fe0c0a10f67fbda1fc8e82c1b)

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements-qwen.txt
.venv/bin/hf download mlx-community/Qwen3-4B-Instruct-2507-4bit \
  --revision 50d427756c6b1b2fe0c0a10f67fbda1fc8e82c1b \
  --local-dir models/Qwen3-4B-Instruct-2507-4bit
.venv/bin/python -B server.py --port 8876
```

已有同版本权重时，可以用环境变量 `LIFE_COACH_MODEL_PATH` 指向包含 `model.safetensors` 的模型目录，跳过下载。如果端口已被规则模式占用，先停止该进程。在咨询页可以用 “I’m at home with a resistance band and want to move but don’t know where to start.” 跑一次选方向和查看出处的流程。

手机和 Mac 连接同一可信局域网时，在启动命令中添加 `--lan-address` 和 Mac 的私有 IPv4 地址，再从手机打开该地址的 `8876/consult.html`。推理仍在 Mac 上运行。可用 `--data` 指定独立的测试目录。默认运行数据存放在 `runtime/`。

首版英语可手动选择或使用 Auto。当前仅发布英文，自动模式遇到设备偏好未匹配或定位不可用时回退到英语。

## 复测

```sh
python3 -B -m unittest discover -s tests -p 'test_*.py'
.venv/bin/python -B tests/smoke_standalone_coach.py --output /tmp/ai-coach-standalone-smoke.json
```

复测使用独立临时数据空间。真实模型脚本覆盖方向选择、直接提问、来源、越界停止、浏览器空间隔离、进程重启及删除。项目团队使用中文开发与验收，产品界面与模型样例按发布语言验证。 [本机验收记录](docs/本机验收记录-V1.3.md) · [接口契约](CONTRACT.md) · [团队 Skill](.agents/skills/ai-coach-delivery/SKILL.md)

## 参与迭代

可以在 GitHub 提 Issue 讨论功能，或 Fork 后在自己的分支修改，提交 Pull Request 合并到 `main`。提交前请跑复测，并在 PR 里说明改动、复现方式和验收结果。

独立咨询页面在 `web/consult.html`、`web/consult.css` 和 `web/consult.js`。咨询流程在 `standalone_coach.py`，引用资料在 `data/standalone-knowledge.json`。

## 既有训练和视觉功能

训练页保留训练会话、实际组次与休息记录、会话内咨询、训练总结和视频观察入口。会话内英文咨询也有独立的真实模型复测脚本 `tests/smoke_english_coach.py`。

视频分析需要另备 Python 视觉环境、媒体工具和模型权重。在启动服务前，将 `PIVOT_VISION_PYTHON` 指向视觉环境的 Python，将 `PIVOT_MEDIA_TOOLS` 指向含 `ffmpeg` 和 `ffprobe` 的目录，将 `PIVOT_VISION_REPOS` 指向含 `Good-GYM-master/models/` 的目录。视觉环境使用 `rtmlib`、`onnxruntime`、`numpy` 和 `opencv-python`。权重文件名见视觉入口。 [视觉入口](vendor/pivot_mobile/video_engine/vision.py) · [第三方许可](THIRD_PARTY_NOTICES.md)

## 许可证

项目自有代码采用 MIT 许可证。第三方组件、图片和模型沿用各自的许可。 [MIT 许可证](LICENSE) · [第三方许可](THIRD_PARTY_NOTICES.md)
