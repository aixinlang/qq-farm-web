# yangugu.xyz 部署说明

本项目已新增带登录保护的 Web 服务：

```powershell
.\.venv\Scripts\python.exe .\src\web_server.py --host 0.0.0.0 --port 8000
```

默认账号和密码均为：

```text
admin
```

登录后可在 `/change-password` 修改密码；不提供注册入口。

## 本机一键启动

双击项目根目录的：

```text
一键启动看板.bat
```

本机访问：

```text
http://127.0.0.1:8000
```

局域网访问：

```text
http://本机IP:8000
```

## 绑定 yangugu.xyz

要让互联网通过 `yangugu.xyz` 访问，需要满足三件事：

1. `yangugu.xyz` 的 DNS A 记录指向服务器公网 IP。
2. 服务器防火墙开放 80/443，并把请求反向代理到本项目的 `127.0.0.1:8000`。
3. 服务在服务器上持续运行，建议用 Windows 计划任务、NSSM 或 Linux systemd。

Nginx 示例：

```nginx
server {
    listen 80;
    server_name yangugu.xyz www.yangugu.xyz;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

配置 HTTPS 时，可用 certbot 或云服务商证书管理功能给 `yangugu.xyz` 签发证书。
