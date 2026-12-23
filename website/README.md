# 拾源 SourceLoom 官网

[打开本地预览](public/index.html) · [桌面效果](preview-1440.png) · [手机效果](preview-390.png)

官网前台使用静态素材和内置演示数据。访客可以检索、查阅、对照版本和复制 Markdown。智能回答是预设示例。网页不连接个人知识库，不上传文件。点击演示按钮后才加载 2 分 09 秒的真人宣传片。

## 站点统计

已部署 v0.7.0 官网时使用 [统计增量包](dist/SourceLoom-Stats-Update.zip)，按 [宝塔 PHP 8.2 部署指南](宝塔统计后台部署.md) 初始化并同步 Nginx 日志。新版整站包也包含统计功能。原有静态页面和下载不依赖统计服务，后台需要 PHP 8.2 和 PDO_SQLite。下文的独立 Nginx 示例仅适用于静态站，不含 PHP 解析配置。不要在静态服务器公开 PHP 源文件。

用 PowerShell 执行 `.\website\package.ps1 -StatsOnly` 可单独构建增量包。用 `python -X utf8 website/check-stats.py` 测试 PHP 登录、访问、下载、日志导入、CSV 与移动端。测试程序默认使用工作区临时目录内的 PHP 8.2，也可在命令末尾传入 php.exe 路径。

## 官网部署

正式地址为 [yangzz.online/SourceLoom/](https://yangzz.online/SourceLoom/)，区分大小写。两个主下载按钮都指向当前站点下的 `./assets/SourceLoom_0.13.0_x64-setup.exe`，GitHub 发布页用作备用。一次完整下载约占 177.8 MB 出站流量。

宝塔已有网站时，将 [阿里云部署包](dist/SourceLoom-Web-Aliyun.zip) 解压到站点根目录下的 `SourceLoom/`，确保 `SourceLoom/index.html` 和 `SourceLoom/assets/` 同级。也可以把 [目录版压缩包](dist/SourceLoom.zip) 解压到网站根目录，它已包含顶层 SourceLoom 目录。更新时先备份线上版本。不要覆盖主站的 index.html。保持原有站点和 HTTPS 配置。

## 阿里云轻量服务器部署

如果服务器上已有网站或管理面板，请为拾源创建独立站点和目录，保留其他站点的文件和配置。

### 通过站点管理面板

1. 新建静态站点，填写你的域名，设置独立的网站根目录。
2. 将选中的 ZIP 上传到该目录并解压。若面板限制上传大小，可以通过 SFTP 上传。确保首页文件直接位于根目录，旁边应有 `site.css`、`site.js` 和 `assets/`。
3. 将默认首页设为 `index.html`。确认网页可访问后，移走服务器网站目录中的压缩包。
4. 将域名的 A 记录指向服务器公网 IPv4，在轻量服务器防火墙中配置网站所用的 80 和 443 端口。用面板为域名配置 HTTPS。若使用中国内地节点，发布前确认域名备案状态，按实际备案信息补充页脚。
5. 从另一部设备打开网址，检查演示视频和安装包下载。若下载的文件是 HTML，检查站点是否把找不到的文件重写到了首页。

### Linux 和 Nginx

以下示例假设服务器已经安装 Nginx，且主配置引入了 `/etc/nginx/conf.d/*.conf`。先将 ZIP 和 [站点配置示例](sourceloom.nginx.conf) 传至服务器用户的家目录，把配置中的 `downloads.example.com` 换成实际域名。HTTPS 可以通过现有网关或证书管理工具另行配置。

```sh
sudo mkdir -p /var/www/sourceloom
sudo unzip -n "$HOME/SourceLoom-Web-Aliyun.zip" -d /var/www/sourceloom
sudo cp -n "$HOME/sourceloom.nginx.conf" /etc/nginx/conf.d/sourceloom.conf
sudo nginx -t && sudo systemctl reload nginx
```

这组命令用于新站，不覆盖已有同名文件。更新时建议先在新目录解压、检查，再切换网站根目录。只将压缩包内的文件设为公开内容，不要把整个工程作为站点目录。

## 版本与后期维护

安装包来自 [GitHub v0.13.0](https://github.com/JunyangLian/SourceLoom/releases/tag/v0.13.0)，文件名为 `SourceLoom_0.13.0_x64-setup.exe`，共 186423571 字节。页面底部提供 SHA-256。发布版本被固定，避免本机镜像和 GitHub 指向不同版本。

- 在 `public/index.html` 调整文案与链接，在 `public/site.css` 调整视觉样式，在 `public/site.js` 维护示例数据和交互。
- 换版本时同时更新页面中的版本号、发布链接、安装包文件名、大小和校验值，以及打包脚本、检查脚本中的版本与校验值。将同版本安装包路径传给打包脚本。
- 打包在 Windows PowerShell 中执行。首次打包后安装包会复制到 `public/assets/`，后续可以省略 `-Installer` 复用本地副本。自托管版打包前会校验安装包。生成目录 `dist/` 已被仓库忽略。
- 本地检查用 Python、Playwright 和 Edge。脚本在回环地址临时启动服务器，测试菜单、检索、资料预览、视频与下载，校验安装包后退出，不运行安装程序。

```powershell
# 在仓库根目录运行
.\website\package.ps1 -Installer .tmp\web-release\SourceLoom_0.13.0_x64-setup.exe
python -X utf8 website/check.py
```
