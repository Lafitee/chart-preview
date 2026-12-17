# KSM to SDVX

原「铺面预览软件」，用于在 Windows 上扫描和预览 KSH、KSON、VOX，以及将 KSM 铺面转换为目标游戏歌曲 Mod。

支持多扫描路径、歌曲分类、全部难度预览、单曲/批量转铺、同音频分组、编号冲突检查、替换旧转铺、资源补齐、可调镜头映射和运行日志。

v0.3.2 支持六代和七代难度导出、变拍小节等高预览与单行难度栏。

## 获取与运行

普通使用者请在 [Releases](https://github.com/Lafitee/chart-preview/releases/latest) 下载 **KSM-to-SDVX-win-x64.exe**（可改名为KSM to SDVX.exe），放在可写入的文件夹中直接运行。v0.3.2 面向 Windows 10/11 x64，.NET、Python、转换脚本、FFmpeg、KSH 读取器和日语组件均已内置，无需另装环境或携带外置脚本。首次使用会自动准备本地缓存，设置和日志照常保存。

已有用户可关闭软件后替换 EXE，保留原有设置文件。操作说明见 [使用说明](docs/使用说明.md)；源码构建与验证见 [构建说明](docs/构建说明.md)。

## 许可与分发

第三方组件许可及来源见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 和 `licenses`，其中日语转写组件 pykakasi 标注 GPL-3.0-or-later。
