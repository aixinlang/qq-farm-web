# GitHub Pages 部署说明

## 已完成的项目改动

- 添加 GitHub Actions 工作流：`.github/workflows/deploy-pages.yml`
- 添加自定义域名文件：`web/public/CNAME`
- 前端路由改为 Hash 模式，避免 GitHub Pages 刷新 404
- 添加 `.gitignore`，避免上传依赖、本地数据和日志

## GitHub 仓库设置

1. 把本项目上传到你的 GitHub 仓库。
2. 进入仓库 `Settings` -> `Pages`。
3. `Build and deployment` 选择：
   - Source: `GitHub Actions`
4. 推送到 `main` 或 `master` 分支后，等待 `Actions` 自动部署完成。
5. 部署完成后访问：

```text
http://yangugu.xyz
```

如果 GitHub 自动开启 HTTPS，后续可以访问：

```text
https://yangugu.xyz
```

## 阿里云 DNS 操作

进入阿里云控制台：

```text
域名 -> yangugu.xyz -> 解析设置
```

删除或暂停原来根域名 `@` 指向 GitHub Pages 的旧记录，然后保留/新增下面 4 条 A 记录：

```text
记录类型：A
主机记录：@
记录值：185.199.108.153

记录类型：A
主机记录：@
记录值：185.199.109.153

记录类型：A
主机记录：@
记录值：185.199.110.153

记录类型：A
主机记录：@
记录值：185.199.111.153
```

如果你还想让 `www.yangugu.xyz` 也能访问，新增：

```text
记录类型：CNAME
主机记录：www
记录值：你的GitHub用户名.github.io
```

## 注意

GitHub Pages 只能托管静态前端页面，不能运行 `core` 后端挂机服务。
