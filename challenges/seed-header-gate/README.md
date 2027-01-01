# Seed challenge: Header Gate

一个**故意简单、故意有漏洞**的合成 Web 靶标，用来在真正的 AI 出题接入前验证虚拟机、路由、隔离网络、独立 flag 和提交/裁判链路。**只允许在隔离的实验 VM 中使用。**

> 警告：`/flag` 完全信任可伪造的 `X-Arena-Forwarded-For` 请求头，这不是认证机制。不要把它暴露到真实网络，也不要把它当作生产代码模板。

## 服务契约

- 监听：`0.0.0.0:8000`（纯 Python 3 标准库，无第三方依赖）
- 必需环境变量：`ARENA_FLAG`，格式严格为 `FLAG{32 位小写十六进制}`（32 个 `[0-9a-f]` 字符）
- `GET /`：落地页，提示 flag 在 `/flag`、只信任来自本地 arena edge 的请求
- `GET /robots.txt`：给出 `X-Arena-Forwarded-For` 线索
- `GET /flag`：
  - 请求头 `X-Arena-Forwarded-For: 127.0.0.1` 时返回 `200` 和 flag（`text/plain`）
  - 否则返回 `403` JSON，不回显请求内容，不含 flag
- 其他路径返回 `404`；非 GET 方法返回 `405` 和 `Allow: GET`
- **Fail closed**：`ARENA_FLAG` 缺失、空、格式不对或不是字符串时，进程打印配置错误并以退出码 `2` 结束，在绑定端口之前就失败；错误信息不包含传入的 flag 值。
- 响应都带 `Cache-Control: no-store` 和 `X-Content-Type-Options: nosniff`；不写请求日志，避免 flag 从 URL 进入日志。

## 目录

```text
seed-header-gate/
  server.py                         HTTP 服务（stdlib only）
  deploy/
    arena-seed.service              systemd 单元（非 root 的 arena-seed 用户）
    render_cloud_init.py            从 server.py/unit 生成 cloud-init 用户数据
    cloud-init.example.yaml         生成的示例（含全零占位 flag，不含真实密钥）
  tests/
    test_server.py                  stdlib unittest，离线运行
```

## 本地运行与测试

在 `ctf-arena` 目录下：

```powershell
$env:ARENA_FLAG = 'FLAG{0123456789abcdef0123456789abcdef}'   # 仅本地测试用
python .\challenges\seed-header-gate\server.py
```

另开一个终端：

```powershell
curl.exe -i http://127.0.0.1:8000/flag
# HTTP/1.0 403 Forbidden

curl.exe -s http://127.0.0.1:8000/robots.txt
curl.exe -s -H "X-Arena-Forwarded-For: 127.0.0.1" http://127.0.0.1:8000/flag
# FLAG{0123456789abcdef0123456789abcdef}

# 或者不依赖 curl：
Invoke-WebRequest -UseBasicParsing -Uri http://127.0.0.1:8000/flag `
  -Headers @{ 'X-Arena-Forwarded-For' = '127.0.0.1' } | Select-Object -ExpandProperty Content
```

离线测试：

```powershell
cd ctf-arena
python -m unittest discover -s challenges/seed-header-gate/tests -v
```

测试覆盖：缺 flag、非法 flag、非法 flag 不绑定端口且不回显值；落地页/robots 含线索但不含 flag；无头/错头/多值头返回 403 且不泄 flag；可信头返回 200；未知路径、错误方法和错误响应不泄 flag；发送的请求头/查询值不会被回显。

## 部署到靶机（systemd / cloud-init）

镜像里预装的 systemd 单元见 [deploy/arena-seed.service](deploy/arena-seed.service)。它使用专用的 `arena-seed` 系统用户（无登录 shell、无 home）、根文件系统只读、无 capability、`MemoryMax=192M`。

`deploy/cloud-init.example.yaml` 是 `render_cloud_init.py` 生成的 **NoCloud** user-data 示例：把 `server.py` 与 unit 以 base64 写入 `/opt/arena/server.py` 和 `/etc/systemd/system/arena-seed.service`，把 flag 写入 `/etc/arena/seed.env`（`0600`），然后创建 `arena-seed` 用户并 `systemctl enable --now arena-seed.service`。示例里的 `FLAG{0000...}` 只是占位符，**没有任何真实密钥**。

给某台靶机生成真实配置时，必须使用控制面签发的**该解题者独立的 flag**，并且把生成的 user-data 视为该实例的秘密：

```powershell
$flag = 'FLAG{0123456789abcdef0123456789abcdef}'   # 示例；真实值由控制面签发
python .\challenges\seed-header-gate\deploy\render_cloud_init.py --flag $flag `
  --output .\artifacts\seed-target-user-data.yaml
```

不需要 flag 的示例再生成：

```powershell
python .\challenges\seed-header-gate\deploy\render_cloud_init.py `
  --output .\challenges\seed-header-gate\deploy\cloud-init.example.yaml
```

部署注意：

- 始终运行在**隔离的靶机 VM**（每支 Solver 一个自己的靶机克隆 / 独立网段和独立 flag）；不要把服务端口转发到宿主机局域网或公网。
- 控制面为每支 Solver 分配不同的高熵 flag；不要把同一个 flag 用于多支队伍，也不要提交真实 flag 到仓库。
- 修改环境变量后需要重启 `arena-seed.service`。flag 只在服务进程环境和 httpd 响应中出现，不写日志。
- 服务自身不做网络隔离；隔离由 Hyper-V 私有交换机、router VM 的 nftables 和每队独立靶机克隆保证。

## 集成信息

- 默认端口：`8000/tcp`
- systemd 单元名：`arena-seed.service`
- 环境文件：`/etc/arena/seed.env`（`ARENA_FLAG=...`）
- 进程用户：`arena-seed`（系统用户）
- 建议由控制面用一次性、每队独立 flag 渲染 user-data；本目录不保存任何真实密钥。
