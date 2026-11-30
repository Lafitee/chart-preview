# 第三方组件

本次整理没有为项目自有代码指定统一开源许可证。第三方内容保留各自的原许可；其中 GPL 组件不被重新标记为 MIT。源码包附有日语转写完整构建输入 ZIP；运行包的主 EXE 内包含同一 ZIP（可用 ZIP 工具读取），其中保留完整 Python 源文件和许可。

| 组件 | 本次版本 / 标注许可 | 随附内容或安装方式 |
|---|---|---|
| libkson / nlohmann-json / LLVM runtime | 见 licenses/KSH组件许可.txt | KSH 组件、入口源码（源码包）及原许可；libkson 上游：https://github.com/kshootmania/libkson |
| pykakasi | 2.3.0 / GPL-3.0-or-later | 日语转写源码和 COPYING；https://github.com/miurahr/pykakasi |
| jaconv | 0.5.0 / MIT | 转写组件内含源码和原许可 |
| Deprecated | 3.0.1 / MIT | 转写组件内含源码和原许可 |
| wrapt | 2.5.2 / BSD-2-Clause | 转写组件内含源码和原许可 |
| NumPy | 2.5.4 / 包含 BSD-3-Clause 等，见其原许可 | 由安装脚本获取；https://numpy.org/ |
| Pillow | 13.0.0 / MIT-CMU | 由安装脚本获取；https://python-pillow.org/ |
| imageio-ffmpeg | 0.7.0 / BSD-2-Clause（Python 封装） | 由安装脚本获取；https://github.com/imageio/imageio-ffmpeg |
| FFmpeg | 许可取决于实际安装的构建 | 由 imageio-ffmpeg 安装包提供，不在本 ZIP 内分发；https://ffmpeg.org/ |

NumPy、Pillow、imageio-ffmpeg 的代码、编译扩展和 FFmpeg 二进制不在上传包内。安装后其原许可随 wheel 放在 tools/vendor 中；此目录已被 Git 排除。图标来自软件维护者提供的图片，未附加或推定新的图像许可。
