# Tide · 无线耳机

BB-0305 · Blender 4.5.3 LTS · Cycles / AgX · 1920 × 1080 · 24 fps · 30 秒

[播放 30 秒审片版](https://raw.githubusercontent.com/sansi112/tide-studio-5459/main/Review_v0.9.mp4) · [查看 10 秒试片](https://raw.githubusercontent.com/sansi112/tide-studio-5459/main/Trial_v0.1.mp4) · [三镜源工程](https://raw.githubusercontent.com/sansi112/tide-studio-5459/main/Tide_Project.zip)

![三镜首、中、尾画面与时间码](Contact.jpg)

[下载全部分卷](https://github.com/sansi112/tide-studio-5459/releases/tag/v1.0) · [1080p 成片](https://github.com/sansi112/tide-studio-5459/releases/download/v1.0/Tide_Film.zip) · [核对分卷清单](parts.json)

## 先检查一个镜头

将本页的 Tide_Project.zip 解压到空目录。打开 Tide/01_project/SH02.blend 即可复算该镜。打开 SH02 的第 139 帧看单耳提起，在第 221 帧核对回位。 每镜保留材质节点、控制骨骼、相机动画和内嵌刚体缓存。该压缩包还带剪辑工程和音轨，重连剪辑图序需完整恢复全部分卷。

## 完整恢复

在本仓库代码 ZIP 解压目录执行。恢复工具使用 Python 3.12 标准库，下载全部 363 个独立 ZIP，共 5.085 GB。建议预留 15 GB 空间。网络中断后可重跑，已核对的 ZIP 会复用。也可先将各 ZIP 放在同一目录，给第一条命令追加 `--offline 目录路径`。

```text
python restore.py ./delivery --jobs 4
python verify.py ./delivery/Tide
blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P reopen.py -- ./delivery/Tide
```

第二条命令需要 FFmpeg。第三条使用 Blender 4.5.3 LTS。还原后先读 `Tide/delivery.md`。母版在 `07_output/Tide_v1.0.mp4`，剪辑工程在 `05_edit/Master.blend`。各镜按本地 1–240 帧输出 16 位 RGB PNG，剪辑切点为全片第 241、481 帧。源工程用 AgX，VSE 用 Standard 读入已映射的 sRGB 图序。本机不同目录、干净配置复验通过，未在第二台实体电脑测试。

[验收表](acceptance.csv) · [逐文件授权附件](contract_files.csv) · [权属说明](rights.md) · [素材清单](third_party.csv) · [校验记录](checks.txt)

等待客户看片确认。授权附件未签署。每秒人民币 25 元，按 30 秒估算 750 元，以客户验收的有效秒数为准。
