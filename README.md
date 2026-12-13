# AI Coach V1.5

[查看四组英文咨询的前后对照](https://tiandee0801-stack.github.io/life-fitness-demo/#v15-comparison) · [V1.5.0 下载与发布记录](https://github.com/tiandee0801-stack/ai-coach-mvp/releases/tag/v1.5.0) · [复测方法与证据](docs/V1.5.md)

AI Coach 是给海外成年用户使用的健身咨询 MVP。用户可以用英文描述当下的训练条件，也可以直接提问。Coach 只补问会影响建议的信息。用户还没确定练什么时，可以先选一个方向，再得到一条附出处的起步建议。咨询在本机处理，同一浏览器可以回看和删除记录。

**V1.5 的关键变化**　用户说 “My resistance band broke.” 后，Coach 保留力量目标，移除弹力带方向。用户说 “What if I don’t have a band?” 时，Coach 会先确认，避免把假设当成事实。用户提到身体不适时，匹配到风险规则会暂停个体指导并建议寻求专业支持。英文规则仍有覆盖限制，本项目仅用于一般运动知识演示。

从咨询首页选择 “I have limited space”，发送后核对目标、器械和空间。点选方向，查看英文提示和出处。答复下方可分别评价“有帮助”和“问题已解决”，选择可以修改或撤回。

| 当前条件与选项 | 回复、出处和反馈 |
| --- | --- |
| <img src="artifacts/v15-rc1/one-direction-390.png" width="280" alt="无器械、无地面活动空间的力量训练方向"> | <img src="artifacts/v15-rc1/answer-feedback-390.png" width="280" alt="动作提示、资料出处与两项可选反馈"> |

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

当前咨询支持 English 和 Auto。自动模式根据浏览器偏好匹配，当前仅发布英文，无法匹配时回退到英语。不会请求定位。咨询保存在本机服务中，清除浏览器 Cookie 后可能失去访问旧记录的入口。需要删除时请先在 History 操作。

## 复测

```sh
python3 -B -m unittest discover -s tests -p 'test_*.py'
.venv/bin/python -B tests/smoke_standalone_coach.py --output /tmp/ai-coach-standalone-smoke.json
.venv/bin/python -B tests/smoke_consultation_variants.py --output /tmp/ai-coach-variants.json
```

复测使用独立临时数据空间。真实模型脚本覆盖方向选择、直接提问、来源、越界停止、浏览器空间隔离、进程重启及删除。项目团队使用中文开发与验收，产品界面与模型样例按发布语言验证。 [本机验收记录](docs/本机验收记录-V1.3.md) · [接口契约](CONTRACT.md) · [团队 Skill](.agents/skills/ai-coach-delivery/SKILL.md)

## 参与迭代

可以在 GitHub 提 Issue 讨论功能，或 Fork 后在自己的分支修改，提交 Pull Request 合并到 `main`。提交前请跑复测，并在 PR 里说明改动、复现方式和验收结果。

独立咨询页面在 `web/consult.html`、`web/consult.css` 和 `web/consult.js`。咨询流程在 `standalone_coach.py`，引用资料在 `data/knowledge.json` 和 `data/standalone-knowledge.json`。

在得到参与者同意且试验服务停止写入后，用 `python3 -B consultation_metrics.py --data <试验目录>` 汇总已保存咨询和反馈。报告仅含计数。已删除的咨询、放弃和未保存的故障不在统计中。不要把原文、Cookie 或试用数据库上传到仓库。

## 既有训练和视觉功能

训练页保留训练会话、实际组次与休息记录、会话内咨询、训练总结和视频观察入口。会话内英文咨询也有独立的真实模型复测脚本 `tests/smoke_english_coach.py`。

视频分析需要另备 Python 视觉环境、媒体工具和模型权重。在启动服务前，将 `PIVOT_VISION_PYTHON` 指向视觉环境的 Python，将 `PIVOT_MEDIA_TOOLS` 指向含 `ffmpeg` 和 `ffprobe` 的目录，将 `PIVOT_VISION_REPOS` 指向含 `Good-GYM-master/models/` 的目录。视觉环境使用 `rtmlib`、`onnxruntime`、`numpy` 和 `opencv-python`。权重文件名见视觉入口。 [视觉入口](vendor/pivot_mobile/video_engine/vision.py) · [第三方许可](THIRD_PARTY_NOTICES.md)

## 许可证

项目自有代码采用 MIT 许可证。第三方组件、图片和模型沿用各自的许可。 [MIT 许可证](LICENSE) · [第三方许可](THIRD_PARTY_NOTICES.md)
