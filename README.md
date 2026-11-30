# 铺面预览软件 / Chart Preview

Windows 桌面软件，用于扫描和预览 KSH、KSON、VOX，以及将 KSM 铺面转换为目标游戏歌曲 Mod。

支持多扫描路径、歌曲分类、全部难度预览、单曲/批量转铺、同音频分组、编号冲突检查、替换旧转铺、资源补齐、可调镜头映射和运行日志。

## 获取与运行

普通使用者请下载本项目 Releases 中的 `chart-preview-windows-x64.zip`，解压后参照 `docs/使用说明.md`。首次使用需安装 Python 3.14 x64，然后运行 `安装依赖.ps1`。运行包不捆绑 Python 或已安装的 NumPy/FFmpeg 等大体积依赖。

## 从源码构建

环境：Windows 10/11 x64、.NET Framework 4.8、Python 3.14 x64。C# 构建使用系统 .NET Framework 的编译器，不依赖 Visual Studio 工程文件。

在仓库根目录的 PowerShell 中运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\安装依赖.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\构建软件.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\检查环境.ps1
```

构建结果位于 `铺面预览软件/工作文件/铺面预览软件.exe`。请保留该目录中的 Python 脚本、KSH 读取组件及仓库根目录的 `tools` 层级。

`tools/reference/romaji-component.zip` 是构建输入，包含日语转写源码及原许可，构建后附加到主 EXE，用户不需另装日语转写包。`ksh2kson.exe` 是随附的 KSH 读取组件，封装入口源码为 `KshToKson.cpp`；基于 libkson 提交 `76fa185946ef27d33e335a4b72177763e11a0884`。本快照提供该组件的现成二进制和封装入口，不含 libkson 全部源码和原构建工具链；自行重建该辅助组件需另取对应上游源码。

Python 的三个安装依赖固定为本机验证版本，见 `requirements.txt`。如果这些版本暂时不能从所用镜像获取，请使用能提供相应 Python 3.14 Windows wheel 的来源；没有验证过的版本不要直接作为等价替换。

## 验证

构建并安装依赖后运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\测试.ps1
```

测试自行生成短音频及 KSH/KSON 夹具，验证替换、故障恢复、编号冲突、同音频合并和同步。无需歌曲库、游戏 DLL 或原版素材；不启动游戏。生成文件与个人配置已在 `.gitignore` 中排除。

## 目录

- `铺面预览软件/工作文件`：WPF 界面、扫描器、Python 转换与管理逻辑、KSH 读取组件。
- `tools/convert_latent.py`、`tools/verify_conversion.py`：当前转换器使用的基础函数与回读检查。保留的旧独立演示入口需要未随包提供的样例素材；日常使用从主 EXE 进入。
- `tools/reference/romaji-component.zip`：日语转写构建输入。
- `docs`：使用与构建说明。

## 许可与分发

本次整理没有替项目选择统一的开源许可证；将仓库设为 Public 不等于已授予开源许可。第三方组件许可及来源见 `THIRD_PARTY_NOTICES.md` 和 `licenses`，其中日语转写组件 pykakasi 标注 GPL-3.0-or-later。发布时保留原许可文本，项目整体许可由维护者另行确定；图标也不自动适用任何新选的代码许可。

源代码中的一个历史只读游戏目录常量为保护规则而保留；个人扫描路径、账户、日志、管理回收记录、歌曲素材、游戏二进制和反汇编调查文件没有打包。
