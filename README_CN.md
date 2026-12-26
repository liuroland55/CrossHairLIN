# 小林の准星

[English](README.md) | 中文

## 怎么用

1. 去 [Releases](https://github.com/liuroland55/CrossHairLIN/releases) 下载 exe,双击打开,准星就出来了
2. 挑个形状->调调大小和颜色->「保存当前配置」
3. 游戏里选**无边框窗口**模式。独占全屏一般显示不出来

准星被游戏盖住了?勾上「全屏时自动置顶」。

## 能干啥

- 8 种样式,包括自定义图片
- 可移动
- 快捷键、鼠标右键/侧键、手柄,都能控制显示和隐藏
- 给每个游戏配一套准星,进游戏自动换,出来自动换回去
- 准星分享码
- 多屏幕适配
- 能缩到托盘,支持中英文和深浅色

## 注意

- 配置都在 `%APPDATA%/CrosshairApp/`。4.0 的配置旧版本读不了

## 跑源码

```bash
git clone https://github.com/liuroland55/CrossHairLIN.git
cd CrossHairLIN
pip install -r requirements.txt
python crosshair_pyside6.py
```

作者:**林晓CCC**,[B站](https://space.bilibili.com/622769073)

找我玩。MIT License,随便用。
