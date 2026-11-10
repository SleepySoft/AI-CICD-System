# ADR-0052 临时 VM 采用统一能力契约与平台后端

> 日期：2026-11-10 · 状态：已接受
> 关联：FR-ENV-006；[环境规格](../what/environment.md)；[部署机制](../how/deployment.md)

## 背景

CI 需要在干净操作系统中验证从零部署、升级和回滚，容器不能覆盖 systemd、宿主权限、重启恢复等整机行为。
Chronicler 和 Agent 运行宿主可能是 Linux 或 Windows：Linux 的原生能力是 KVM/libvirt，Windows 是 Hyper-V，
两者的命令、镜像格式、网络和快照机制不同。CI 任务不应感知这些差异，也不能获得管理宿主全部 VM 的权限。

## 决策

建立一个 `virtual-machines` 宿主能力组件，对外固定 probe/create/status/ip/destroy 契约，内部按平台选择后端；
首期只发布 Linux/KVM 后端，Windows/Hyper-V 在同一契约下后续实现。

## 备选方案

| 方案 | 否决原因 |
|------|---------|
| Linux、Windows 各建一个独立组件和两套流水线 | 平台差异泄漏到 Jenkins 与 Agent，部署测试逻辑会长期分叉 |
| 只支持 Docker，不提供整机 VM | 无法验证裸机初始化、systemd、网络权限和重启恢复 |
| 直接把 libvirt/Hyper-V 完整管理权限交给 Agent | 可误操作生产 VM、网络和磁盘，资源边界不可审计 |
| 用同一实现层强行兼容两个平台 | 镜像、网络和生命周期原语差异真实存在，会形成大量脆弱条件分支 |

## 后果

Jenkins 与 Agent 只依赖稳定动作和 JSON 结果，平台实现可以分别演进。Linux 通过名称前缀、固定存储根、
build-id 校验和临时差分盘约束破坏范围；组件不负责已有 VM。Windows 版本必须复用相同外部语义，并单独实现
Hyper-V 后端和安全边界。

负面是组件需要维护平台后端，功能不能在 Linux 与 Windows 同步到达；首期 catalog 明确只声明 Linux，
其它平台在计划阶段或 probe 阶段停止。KVM 宿主软件和组权限仍需管理员显式准备，不能由普通 Agent 自动提权。
