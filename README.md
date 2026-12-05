# SonicPeel

一个 macOS 平台的音视频分离工具：把视频 / 音频拆成 **人声 / 伴奏 / 音效** 三条轨，访谈类素材还能再按说话人拆成每人一条轨。

全部 AI 推理在本机完成，音频不上传；只有登录和用量统计需要联网。

> 注意：本仓库只包含源码与文档，**不包含**打包好的 `.app` / `.dmg` 和模型权重。模型需自行准备（见下方「模型依赖」）。

## 功能

- **三轨分离**：人声、伴奏（配乐）、音效一键分离
- **访谈分人**：自动识别说话人，一人一条音轨（最多 4 人；两人重叠说话可真分离）
- **双引擎**：
  - 快档（默认）：Demucs + Bandit + CAM++，约实时 7–8 倍
  - 精修档：BS-RoFormer 六轨 + Bandit + ERes2NetV2 + MossFormer2，约实时 12–15 倍，可细分鼓 / 贝斯 / 吉他 / 钢琴
- **玻璃质感界面**：Swift + AppKit，拖放即用，结果落在源文件旁的 `_sfx` 文件夹
- **团队系统**：登录注册、云端用量统计、停用 / 删除成员

## 目录结构

```
src/
├── 界面/          Swift/AppKit 源码：main.swift、auth.swift、Info.plist 等
├── 后端/          三轨分离、分人、精修档的 Python 脚本
├── 服务端/        纯 Python 标准库的后端 + 管理后台（SQLite，零 pip 依赖）
├── 构建脚本/      编译、签名、打包 DMG 的脚本
└── 旧版Tk界面/    早期 Tk 版本，保留作参考
docs/
└── 架构与实现说明.md   完整的架构、流水线、踩坑记录
```

## 技术栈

| 组件 | 技术 |
|---|---|
| 界面 | Swift 5 / AppKit / NSVisualEffectView |
| 人声伴奏（快档） | Demucs `HDEMUCS_HIGH_MUSDB_PLUS` |
| 人声伴奏（精修） | BS-RoFormer SW 六轨 ONNX |
| 音效分离 | Bandit |
| 声纹 | CAM++（快档）/ ERes2NetV2（精修） |
| 重叠人声 | MossFormer2_SS_16K |
| VAD | FSMN-VAD |
| 后端 | Python 3.11 / torch 2.2.2 / numpy 1.26.4 |
| 服务端 | Python 标准库 + SQLite |

## 快速开始（源码运行后端）

后端脚本可脱离 GUI 单独跑：

```bash
# 三轨分离
python3 src/后端/separate.py 输入.mp4 输出目录 \
  --stems vocals,accompaniment,effects --device cpu

# 精修档
python3 src/后端/pro_separate.py 输入.mp4 输出目录 \
  --stems vocals,accompaniment,effects --device cpu
```

需要自行准备 Python 环境（torch 2.2.2、numpy 1.26.4、demucs、bandit、modelscope 等）与对应模型权重。

## 模型依赖

模型权重体积较大（合计数 GB），未包含在仓库中，请按 `docs/架构与实现说明.md` 的「版本清单」自行下载并放到指定缓存目录。

## 服务端部署

服务端为零依赖单文件，见 `src/服务端/部署说明.md`。**部署前务必修改 `config.json` 里的 `admin_password` 和服务器地址占位符。**

## 已知限制

- 仅 macOS，界面为 Intel x86_64 编译（Apple 芯片需 Rosetta）
- CPU 推理，无批量队列
- 分人上限 4 人
- 视频只导出音频，不生成去人声的视频

## License

MIT — 见 [LICENSE](LICENSE)。
