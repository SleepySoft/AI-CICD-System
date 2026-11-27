# 项目愿景与边界

> 版本：v1.2 · 日期：2026-11-27 · 状态：生效
> 定位：回答"为什么做、做成什么样、不做什么"。规格见 ../what/，机制见 ../how/
> 关联需求：BR-001 ~ BR-009；定位决策 [ADR-0022](../adr/0022-product-positioning-chronicler.md)、[ADR-0053](../adr/0053-external-agent-skill-integration.md)

## 1. WHY — 动机

研发团队的代码、文档、决策和运行证据散落在不同工具中。Chronicler 收集这些工程事实，检查工作与设计的偏离，并积累经过验证的经验，供后续的系统分析和 Agent 工作复用。

## 2. WHAT — 目标摘要

Chronicler 有两条主线，具体边界见 [ADR-0053](../adr/0053-external-agent-skill-integration.md)。

- **程序控制**。Chronicler 按既定流程分析 CI/CD 数据并生成结构化报告。
- **外部 Agent 驱动**。用户在自己选用的 Agent 中开发、测试、统计或编写文档。Agent 通过 SKILL 获取固定版本的规范、提示词和工程数据，按权限调用 Chronicler 的接口，并提交经验与验证证据供复审。`dev-standards` 是这条主线首先读取和遵循的开发规范。

产品本体仍为宿主侧 Chronicler。Docker Compose 栈提供可替换的 Git 托管、CI、身份和项目管理组件（ADR-0020/0022）。

关键边界：底座可整体缺失（无底座单机 = Chronicler + git 即可运行），也可逐组件替换（git 远端任意、任务源可降级，FR-MGR-016）。

## 3. HOW

实现机制见 ../how/manager-architecture.md（supervisor 架构与执行管线）、../how/deployment.md（两段式交付）。

## 4. Non-Goals（明确不做）

- **CI/CD 执行边界**：CI 系统负责执行构建、测试和发布流水线。Chronicler 采集并分析运行证据，外部 Agent 按权限调用已有能力。
- **不引入 K8s**：单容器/compose 粒度足够。
- **外部 Agent 的运行边界**：用户管理 Agent 的安装、登录、会话和远控。Chronicler 通过 SKILL 提供工程支持。
- **支持范围**：提供工程资源、规范、操作接口和产物沉淀。Agent 训练与微调不属于产品范围。
- **不追求大而全的需求管理 GUI 自研**：组合 OpenProject + 需求即代码（见 ADR-0006），且可整体缺席。

## 5. 演进方向

程序控制主线继续完善 CI/CD 分析与报告。外部 Agent 主线优先验证固定版本的规范读取、CI 报告取用和经验写回。 [Manager 里程碑](../what/manager.md) · [ADR-0053](../adr/0053-external-agent-skill-integration.md)
