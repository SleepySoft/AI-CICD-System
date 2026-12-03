# Runbook: 准备并验证 Linux/KVM 临时测试 VM

> 版本：v1.3 · 日期：2026-12-03 · 状态：生效
> 适用：Ubuntu Linux 宿主，CPU 虚拟化已开启，操作者具有 sudo 权限
> 关联：FR-ENV-006、FR-ENV-007；`scripts/setup-vm-linux.sh`；`chronicler/components/virtual-machines/`

## 目的

把 Linux 宿主准备成 Chronicler 可受限管理临时测试 VM 的 KVM/libvirt 节点；不创建或接管生产 VM。

## 步骤

1. 检查硬件虚拟化与 KVM 设备。
   ```bash
   test -e /dev/kvm && ls -l /dev/kvm
   ```
2. 执行宿主准备脚本。脚本安装 KVM/libvirt、OVMF 和 cloud-init 工具，启用默认 NAT 网络，校验后保存
   Ubuntu Noble 云基础镜像，并在部署目录同级的外置 `<部署目录名>-secrets/virtual-machines/` 生成 VM 专用 SSH key；
   既有镜像和 key 不会被覆盖。Noble 默认提供 Python 3.12，
   可覆盖声明 Python ≥3.11 的应用从零部署验收。
   ```bash
   bash scripts/setup-vm-linux.sh
   ```
3. 注销并重新登录，使当前用户取得 `kvm`、`libvirt` 组权限。
4. 新安装时在 Chronicler 自定义初始化方案中选择“临时测试虚拟机（Linux/KVM）”；既有安装按脚本末尾输出
   把非秘密 `VM_*` 字段加入仓库根 `.env`，然后重启 Chronicler。
5. 执行只读能力检查。
   ```bash
   python chronicler/components/virtual-machines/hooks/vm.py probe
   ```
6. 登录 Chronicler 管理员首页，在“研发 / 临时测试虚拟机”卡片点击“环境检查”。需要人工管理时，先用“实例列表”
   确认范围，再以相同构建 ID 执行创建、状态/IP 查询或销毁；销毁对话框必须二次确认。

## 验证

使用专用测试 ID 完成一次完整生命周期；无论中间步骤是否成功，最后都执行 destroy。

```bash
python chronicler/components/virtual-machines/hooks/vm.py create smoke-1
python chronicler/components/virtual-machines/hooks/vm.py list
python chronicler/components/virtual-machines/hooks/vm.py ip smoke-1 --wait 120
python chronicler/components/virtual-machines/hooks/vm.py status smoke-1
python chronicler/components/virtual-machines/hooks/vm.py destroy smoke-1
virsh --connect qemu:///system list --all --name | grep -Fx chronicler-ci-smoke-1 && exit 1 || true
test ! -e /var/lib/libvirt/images/chronicler/runs/chronicler-ci-smoke-1
```

预期：各能力 JSON 均为 `ok=true`，最后 VM 定义和实例目录均不存在。

该基础镜像使用 UEFI 启动。NoCloud seed 以只读 virtio 磁盘而非 SATA CD-ROM 挂载，确保 KVM 优化内核在
systemd 早期 datasource 探测阶段即可识别 cloud-init 配置；不要在本地覆盖这两个启动参数。

## 常见问题

| 现象 | 原因 | 处置 |
|------|------|------|
| `libvirt 不可连接` | 新增组权限尚未进入当前登录会话 | 注销后重新登录，再运行 `id` 确认包含 `kvm`、`libvirt` |
| 长时间没有 IP | 默认 NAT 网络未运行、cloud-init 尚未完成或启动参数被覆盖 | `virsh net-list --all` 检查 default；查看 `virsh console <vm>`，确认 UEFI 与只读 virtio seed 配置仍在 |
| qcow2 permission denied | 存储目录或基础镜像不允许 libvirt/qemu 读取 | 重新执行准备脚本，检查 `/var/lib/libvirt/images/chronicler` 所有权和模式 |

## 回滚

先对所有 `chronicler-ci-*` 测试实例执行组件 `destroy`。确认没有测试 VM 后，可停止 libvirt；基础镜像与专用
SSH key 默认保留以便复用。不要用通配符删除 `/var/lib/libvirt/images`，该目录可能包含其它 VM。
