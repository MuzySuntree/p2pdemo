# udp-hole-punch-demo

一个只使用 Python 标准库的 UDP NAT 打洞验证 Demo，用于测试两台不同网络设备之间是否能建立基础 UDP 直连。

## 项目结构

```text
udp-hole-punch-demo/
  server/
    server.py
  client/
    client.py
  README.md
```

## 工作方式

1. `server.py` 部署在公网服务器上，监听 UDP。
2. 两台客户端分别使用同一个 `roomId` 向服务端注册。
3. 服务端记录每个客户端在服务端侧看到的公网 endpoint：`publicIp:publicPort`。
4. 同一 room 内出现两个客户端后，服务端把 A 的公网 endpoint 发给 B，把 B 的公网 endpoint 发给 A。
5. 客户端收到 `PEER` 后，双方使用同一个 UDP socket 并发收包和发包，每 100ms 向对端公网 endpoint 发送 `PUNCH`，持续 30 秒。
6. 任意一端收到来自对端的 `PUNCH` 或 `PUNCH_ACK` 后打印 `DIRECT_SUCCESS`。

服务端不代理客户端之间的 `PUNCH` 数据；`PUNCH` 必须在两个客户端之间直接传输。

## 协议

客户端发给服务端：

```text
REGISTER roomId clientId localIp localPort timestamp
```

服务端返回注册结果：

```text
REGISTERED publicIp publicPort
```

同一 room 有两个客户端后，服务端分别发送：

```text
PEER peerClientId peerPublicIp peerPublicPort
```

客户端进入打洞阶段后，每 100ms 向对端发送：

```text
PUNCH roomId clientId seq timestamp
```

客户端收到来自对端的 `PUNCH` 后，继续直接回发若干次：

```text
PUNCH_ACK roomId clientId seq timestamp
```

## 运行要求

- Python 3.9+ 推荐。
- 不需要第三方 Python 依赖。
- 公网服务器安全组/防火墙需要放行 UDP `51888`。
- 客户端和服务端都设置了 socket timeout，程序不会永久阻塞在收包上。
- 客户端注册、接收 `PEER`、发送 `PUNCH`、接收 `PUNCH` 全部使用同一个 UDP socket。

## 启动服务端

在公网服务器上运行：

```bash
cd udp-hole-punch-demo/server
python server.py --host 0.0.0.0 --port 51888
```

服务端日志会显示每个客户端的：

- room
- clientId
- 客户端上报的本地地址
- 服务端观察到的公网 endpoint
- 下发给双方的 peer endpoint

## 启动客户端

在两台不同网络的设备上分别运行。

客户端 A：

```bash
cd udp-hole-punch-demo/client
python client.py --server <server_ip>:51888 --room test1 --client A
```

客户端 B：

```bash
cd udp-hole-punch-demo/client
python client.py --server <server_ip>:51888 --room test1 --client B
```

其中：

- `<server_ip>` 替换为公网服务器 IP 或域名。
- 两端必须使用相同 `--room`。
- 两端必须使用不同 `--client`，例如 `A` 和 `B`。

## 客户端日志说明

客户端必须关注以下日志：

- `local UDP bind address`：客户端本地 UDP socket 绑定地址。
- `server observed public endpoint`：服务端看到的公网 `publicIp:publicPort`。
- `peer public endpoint`：服务端下发的对端公网 endpoint。
- `sent per second`：打洞阶段每秒发送的 `PUNCH` 数量。
- `first peer packet`：第一次收到的对端 UDP 包。
- `NAT punching result: DIRECT_SUCCESS / DIRECT_FAILED`：最终结果。

示例成功日志片段：

```text
local UDP bind address: 0.0.0.0:54321
server observed public endpoint: 198.51.100.10:62000
peer public endpoint: B 203.0.113.20:61000
sent per second: 10
first peer packet from 203.0.113.20:61000: PUNCH test1 B 3 1710000000.123456
DIRECT_SUCCESS
NAT punching result: DIRECT_SUCCESS
```

## 成功/失败判断

### DIRECT_SUCCESS

如果出现：

```text
NAT punching result: DIRECT_SUCCESS
```

说明这组网络组合支持基础 UDP NAT 打洞。也就是说，客户端双方可以通过服务端交换的公网 endpoint 进行直接 UDP 通信。

### DIRECT_FAILED

如果 30 秒内未收到对端 UDP 包，会出现：

```text
NAT punching result: DIRECT_FAILED
```

这通常说明当前 Demo 的普通 UDP 打洞策略不足，可能原因包括：

- 对称 NAT 或运营商级 NAT（CGNAT）导致公网端口映射不可预测。
- 防火墙阻止来自陌生 endpoint 的 UDP 入站包。
- NAT 映射超时非常短或策略严格。
- 移动网络、企业网络、校园网对 UDP 有额外限制。
- 服务端观察到的是 IPv4 endpoint，但客户端实际更适合 IPv6 路径。

如果 `DIRECT_FAILED`，但 Tailscale 等工具显示可以直连，说明普通 UDP 打洞策略不足，需要更复杂的路径发现、持续打洞、IPv6 探测、端口预测、多候选地址、或 DERP 类中继兜底机制。

## 常见结果解释

### 两台设备在同一路由器下

如果两台设备在同一个路由器、同一个 Wi-Fi 或同一个局域网下测试，成功结果可能来自：

- NAT hairpin / NAT loopback
- 路由器对内网流量的特殊处理
- 局域网路径影响

这不代表两台设备在异地网络下也一定可行。验证真实跨网打洞时，应使用不同运营商或不同物理网络。

### 手机热点失败

手机热点或移动网络失败时，建议记录：

- 运营商名称。
- 客户端是否有 IPv4、IPv6，或是否只有 IPv6/464XLAT。
- `server observed public endpoint` 的 IP 和端口。
- 是否出现过 `first peer packet`。
- 失败发生在哪一端，还是两端都失败。
- 是否开启了系统防火墙、VPN、省电模式或热点隔离。

这些信息有助于判断是 CGNAT、IPv6 路径缺失、防火墙策略，还是普通打洞时序不足。

## 注意事项

- 本 Demo 只验证基础 UDP 打洞，不实现可靠传输、加密、鉴权或中继。
- 服务端只处理 `REGISTER`、`REGISTERED`、`PEER` 控制流程，不转发 peer `PUNCH`。
- 客户端打洞阶段收包和发包并发执行。
- Windows/Linux 均可运行；如 Windows 防火墙弹窗，请允许 Python 进行 UDP 通信。
- 生产系统需要鉴权、限流、重放保护、日志脱敏和更完整的 NAT/IPv6/中继策略。
