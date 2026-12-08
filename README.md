# Local Transfer · 文件助手

电脑与手机之间的本地文本 / 文件互传工具。单文件 EXE，双击即用，无需目标机预装 Python。

> 传输在本地网络内完成，不经过任何外部服务器。

## 功能

- 文本双向实时传输，每条消息带时间戳与「复制」按钮
- 文件互传：HTTP 上传 + SocketIO 通知，单文件上限 4 GB
- 重名文件自动改名（`a.txt` → `a(1).txt`），绝不覆盖
- 「已接收文件」列表，实时刷新，可直接下载
- 手机端「消息存为 txt」：把消息记录导出为 txt
- 一键清空接收目录
- 启动密码保护 + `Ctrl+F11` 全局隐藏窗口
- 页面强制 `no-cache`，避免手机端缓存旧版

## 使用

1. 从 Releases 下载 `local.exe`，双击运行
2. 输入启动密码，进入状态窗
3. 点击「打开网页」访问电脑端；手机访问状态窗显示的手机端地址
4. 需要时点「开启热点」创建无线网络供手机连接（依赖网卡支持）

> 防火墙需放行 TCP 5000（专用网络）。

## 从源码打包

```bash
pip install flask flask-socketio qrcode pyinstaller
pyinstaller build.spec --noconfirm
```

产物为 `dist/local.exe`。打包前请先关闭正在运行的 `local.exe`，否则会占用文件导致 `PermissionError`。

## 技术栈

Python · Flask · Flask-SocketIO · tkinter · PyInstaller

## 许可证

MIT
