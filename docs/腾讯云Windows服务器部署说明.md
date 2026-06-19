# 腾讯云 Windows 服务器部署说明

服务器公网 IP：

```text
101.34.72.123
```

## 一、上传项目

在本机把部署包上传到服务器，例如解压到：

```text
C:\ETF轮动脚本
```

推荐用腾讯云控制台里的“远程桌面登录”或 VNC 登录，然后在浏览器/网盘/文件上传工具里传 zip 包。

## 二、安装 Python

服务器如果没有 Python，先安装 Windows 版 Python 3.12：

```text
https://www.python.org/downloads/windows/
```

安装时勾选：

```text
Add python.exe to PATH
```

## 三、先前台启动测试

进入项目目录，双击：

```text
服务器前台启动.bat
```

服务器本机测试：

```text
http://127.0.0.1:8000
```

公网测试：

```text
http://101.34.72.123:8000
```

默认账号和密码：

```text
admin / admin
```

登录后访问 `/change-password` 修改密码。

## 四、开放端口

需要开放两层防火墙：

1. 腾讯云控制台安全组：放行 TCP `8000`。
2. Windows 防火墙：新增入站规则，放行 TCP `8000`。

## 五、设置开机自启

确认前台启动可以访问后，以管理员身份打开 PowerShell，进入项目目录后执行：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\服务器安装开机自启.ps1
```

卸载开机自启：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\服务器卸载开机自启.ps1
```

## 六、绑定域名

如果只用 IP 访问，地址是：

```text
http://101.34.72.123:8000
```

如果要用 `yangugu.xyz`，在域名 DNS 添加或修改 A 记录：

```text
主机记录: @
记录类型: A
记录值: 101.34.72.123
```

国内大陆服务器绑定域名长期提供网站访问，通常需要完成 ICP 备案。未备案时，建议先用 `http://101.34.72.123:8000` 测试。
