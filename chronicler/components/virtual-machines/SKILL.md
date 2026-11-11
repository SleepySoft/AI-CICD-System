---
name: virtual-machines
description: 管理隔离的临时测试 VM。当前仅支持 Linux 宿主的 KVM/libvirt；适合从干净镜像执行部署验收，不用于控制生产 VM。
---

# 临时测试虚拟机

## 边界

- 只管理配置前缀下、由本组件创建的临时 VM 和差分磁盘。
- 不操作已有 VM，不修改 libvirt 网络，不接触生产目录。
- VM 是部署验收环境；普通单元测试仍优先使用进程或容器。
- 当前后端为 Linux/KVM。其它平台必须先执行 `probe`，不支持时停止。

## 命令

在 AI-CICD-System 仓库根执行：

```bash
python chronicler/components/virtual-machines/hooks/vm.py probe
python chronicler/components/virtual-machines/hooks/vm.py list
python chronicler/components/virtual-machines/hooks/vm.py create <build-id>
python chronicler/components/virtual-machines/hooks/vm.py status <build-id>
python chronicler/components/virtual-machines/hooks/vm.py ip <build-id> --wait 120
python chronicler/components/virtual-machines/hooks/vm.py destroy <build-id>
```

所有命令最后一行输出 JSON。只有 `ok=true` 才算成功；调用方必须在 `finally`/`post always` 中执行
`destroy`。`build-id` 只允许小写字母、数字和连字符，组件会再次校验名称前缀和存储路径。

## 使用顺序

1. `probe`，确认 KVM、libvirt、基础镜像、公钥和存储目录可用。
2. `create`，等待返回 VM 定义成功。
3. `ip --wait 120`，取得 NAT 地址后再 SSH。
4. 上传已构建制品并执行部署测试；不要在 VM 内重新构建同一制品。
5. 无论成功失败均 `destroy`。

安装与宿主准备见 `docs/runbooks/vm-linux.md`。
