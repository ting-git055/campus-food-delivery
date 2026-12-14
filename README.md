# 校园食光 · 校园点餐配送系统（测试项目）

> 面向“校园食堂窗口 + 校外外卖到校门 + 校内接力送到宿舍门口”业务的
> 可运行测试环境与质量保障作品。
>
> 原项目：微信小程序开发竞赛团队参赛作品（**一等奖**，未上线运营），我在团队中负责测试部分。

[![CI](https://github.com/ting-git055/campus-food-delivery/actions/workflows/ci.yml/badge.svg)](https://github.com/ting-git055/campus-food-delivery/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![API tests](https://img.shields.io/badge/API%20tests-123%20passed-2ea44f)
![UI smoke](https://img.shields.io/badge/Selenium%20smoke-9%2F9%20passed-2ea44f)

**GitHub：** <https://github.com/ting-git055/campus-food-delivery>

---

## 关于本仓库

大学期间，我们团队参加微信小程序开发竞赛，做了一个校园点餐配送小程序，并获得
**一等奖**；项目未实际上线运营。学生可以在小程序里点食堂窗口的餐，也可以点校外外卖；
食堂出餐后由校内配送员取走，校外外卖由商家骑手送到校门口，再由校内配送员接力送到对应
宿舍楼，最后由宿舍楼送餐员送到宿舍门口。

我在原项目中负责测试部分。为了把这段经历沉淀成**可验证、可复现、可讲清楚**的质量保障
作品，本仓库按当时的业务流程重建了一套可运行的测试环境（简化版服务端 + Web 演示端），
并完成了测试设计、接口自动化、数据库一致性校验、并发/幂等测试、Selenium UI 冒烟和
测试文档。

> **说明：** 原项目源码（含微信小程序客户端）未保留，项目也未实际上线运营。仓库中的
> 被测系统是按原业务模式重建的测试版本，用于展示测试思路与工程能力，并非原团队原始
> 代码；账号、店铺、订单、价格均为演示数据。业务规则来自原项目实践，具体实现、测试
> 脚本与测试数据由本仓库重新编写并在本机真实执行。

## 业务模式

### 两条订单链路

```mermaid
flowchart LR
    S[学生] -->|1. 下单 + 支付| W[食堂窗口]
    S -->|1. 下单 + 支付| M[校外商家]
    W -->|2. 接单 / 备餐 / 出餐| P[食堂取餐点]
    M -->|2. 接单 / 备餐 / 商家骑手送到校门| G[校门取货点]
    P -->|3. 取餐| R[校内配送员]
    G -->|3. 取货| R
    R -->|4. 送到宿舍楼下| B[宿舍楼]
    B -->|5. 接楼内任务| D[宿舍楼送餐员]
    D -->|6. 送到宿舍门口 + 取餐码核验| S
```

* **食堂订单：** 学生下单 → 食堂窗口接单、备餐、出餐 → 校内配送员取餐 → 送到宿舍楼下 →
  宿舍楼送餐员送到门口。
* **校外外卖订单：** 学生下单 → 商家接单、备餐 → 商家骑手送到校门口 → 校内配送员到校门取货 →
  送到宿舍楼下 → 宿舍楼送餐员送到门口。

### 角色

| 角色 | 主要职责 |
|---|---|
| 学生 | 浏览食堂窗口 / 校外商家、下单、支付、取消、查看配送进度与取餐码 |
| 食堂窗口 | 接单、备餐、出餐，通知校内配送员取餐 |
| 校外商家 | 接单、备餐、标记“骑手已到校门” |
| 校内配送员 | 接取待取餐 / 已到校门的任务，送到宿舍楼下 |
| 宿舍楼送餐员 | 接取本楼的楼内任务，送到宿舍门口并核验取餐码 |
| 管理员 | 查看订单、状态分布、店铺经营与配送时效统计 |

### 订单状态机

```mermaid
stateDiagram-v2
    [*] --> PENDING_PAYMENT: 提交订单（扣减库存）
    PENDING_PAYMENT --> PAID: 模拟支付
    PENDING_PAYMENT --> CANCELLED: 学生取消
    PAID --> ACCEPTED: 店铺接单
    PAID --> CANCELLED: 学生取消（回补库存）
    ACCEPTED --> READY_FOR_PICKUP: 食堂出餐 / 商家骑手到校门
    READY_FOR_PICKUP --> PICKED_UP: 校内配送员接取任务
    PICKED_UP --> AT_BUILDING: 送到宿舍楼下
    AT_BUILDING --> OUT_FOR_DELIVERY: 宿舍楼送餐员接取楼内任务
    OUT_FOR_DELIVERY --> COMPLETED: 取餐码核验通过
    COMPLETED --> [*]
    CANCELLED --> [*]
```

关键业务规则：

* 一个订单只能来自一个店铺；金额由服务端按菜品单价、数量和店铺规则计算。
* 下单即扣库存；支付前 / 接单前取消会回补库存，重复取消只回补一次。
* 食堂窗口与校外商家走不同的“备餐完成”动作，但都会生成校园配送任务。
* 校园配送任务和楼内任务只能被一个配送员接取；只有被指派的配送员才能推进对应状态。
* 取餐码只对学生本人展示，宿舍楼送餐员必须在送达时输入正确取餐码。
* 下单与支付支持 `Idempotency-Key`，防止重复提交；跨用户互不影响。
* 接口按角色和归属关系做访问控制，取餐码、房间、联系电话等敏感信息按阶段最小化展示。

## 系统结构

```mermaid
flowchart TB
    subgraph Client[演示端]
        U[Web 演示界面<br/>学生 / 窗口 / 商家 / 校内配送 / 楼内送餐 / 管理员]
    end
    subgraph Service[被测服务端]
        API[HTTP JSON API<br/>Python 标准库]
        DB[(SQLite<br/>订单 / 库存 / 任务 / 事件)]
    end
    U --> API
    API --> DB
    API --> T[pytest + requests<br/>123 条接口自动化用例]
    U --> UI[Selenium<br/>9 步端到端冒烟]
    CI[GitHub Actions] --> T
```

| 层 | 技术 | 说明 |
|---|---|---|
| 服务端 | Python 3.11 标准库（`http.server`） | 无第三方运行时依赖；REST JSON API + 静态页面 |
| 数据库 | SQLite（WAL 模式） | 订单、明细、状态事件、库存、任务、幂等键 |
| 演示端 | 原生 HTML / CSS / JavaScript | 移动优先，覆盖 6 类角色工作台 |
| 接口自动化 | pytest + requests | 黑盒接口断言 + 直接查库校验数据一致性 |
| UI 冒烟 | Selenium + Edge（headless） | 学生→食堂→校内配送→宿舍送餐→管理员的端到端链路 |
| CI | GitHub Actions | Python 3.11，自动执行全量自动化测试 |

## 测试工作与结果

### 测试分层

| 层级 | 工具 / 方式 | 结果 |
|---|---|---|
| 接口功能测试 | pytest + requests | **123 / 123 通过** |
| 数据库一致性校验 | SQLite 查询 + 断言 | 金额、库存、事件、任务、幂等键与接口返回一致 |
| 并发与幂等 | 多线程 + `threading.Barrier` | **8 个并发场景**全部通过（抢单、库存、取消、支付、送达、幂等） |
| UI 端到端冒烟 | Selenium + headless Edge | **9 / 9 步骤通过** |
| 页面走查 | 截图与人工检查 | 发现并修复 **2 个界面布局缺陷** |

### 自动化用例分布

| 模块 | 用例数 | 主要关注点 |
|---|---:|---|
| 认证与账号 | 18 | 登录 / 注册 / 会话过期 / 登出 / 角色不能提权 / SQL 注入尝试 |
| 店铺与菜单 | 10 | 店铺筛选、详情、下架菜品可见性、宿舍楼、未登录访问 |
| 下单 / 支付 / 取消 | 44 | 金额计算、起送价、数量边界、库存、幂等、支付与取消状态、参数校验 |
| 订单状态流转 | 25 | 完整食堂 / 商家链路、非法状态、任务归属、取餐码、信息最小化 |
| 权限与数据安全 | 12 | 订单详情归属、角色隔离、取餐码仅学生可见、列表范围 |
| 运营统计 | 6 | 营收、完成数、待取餐 / 待楼内任务数、非管理员拒绝 |
| 并发与幂等 | 8 | 并发抢单、最后一件库存、并发取消 / 支付 / 送达、相同幂等键并发下单 |

### 重点验证的高风险点

* **金额与库存：** 客户端伪造价格 / 状态字段被忽略；未达起送价、菜品下架、库存不足、
  并发扣减最后一件库存均按预期处理；取消后库存只回补一次。
* **状态机：** 未支付不能接单、未接单不能出餐、未出餐不能取餐、未到宿舍楼不能接楼内任务、
  重复确认送达被拒绝；完整链路的 8 条状态事件顺序正确。
* **角色与归属：** 学生不能调用商家 / 配送接口；店铺只能操作自己的订单；校园配送员、
  宿舍送餐员、不同宿舍楼之间互相隔离。
* **任务竞争：** 8 个并发请求争抢同一个校园任务 / 楼内任务时只有 1 个成功；
  并发送达、并发取消、并发支付只产生一次状态变更或库存回补。
* **幂等性：** 同一幂等键重复下单返回同一订单，库存只扣一次；同一键不同请求内容返回冲突；
  不同用户使用相同键互不影响。
* **敏感信息：** 未接取任务前不暴露房间与联系电话；取餐码仅学生本人可见；
  非指派配送员 / 店铺 / 管理员不能获取取餐码。
* **边界与异常：** 数量 0 / 100、数量 99、重复菜品合并后超过 99、空备注 / 超长备注、
  房间号边界、非 4 位取餐码、过期会话、非法 JSON 等均有覆盖。

### 执行证据

* 自动化结果：[`evidence/test_results.json`](evidence/test_results.json)
* 自动化用例明细（Excel）：[`docs/测试用例.xlsx`](docs/测试用例.xlsx)
* Selenium 冒烟结果：[`evidence/ui_smoke_results.json`](evidence/ui_smoke_results.json)
* 测试计划：[`docs/测试计划.md`](docs/测试计划.md)
* 测试报告：[`docs/测试报告.md`](docs/测试报告.md)
* 缺陷记录：[`docs/缺陷记录.md`](docs/缺陷记录.md)
* 接口清单：[`docs/接口说明.md`](docs/接口说明.md)

### 已发现并修复的缺陷

在本仓库的页面走查与截图检查中，发现并修复了 2 个前端布局缺陷：

| 编号 | 现象 | 状态 |
|---|---|---|
| D-01 | 登录后主内容被仍占位的登录容器推到首屏以下，页面看起来“空白” | 已修复 |
| D-02 | 店铺页购物车结算栏未固定在底部，出现在菜品列表下方 | 已修复 |

这两条缺陷属于本次测试环境开发 / 走查阶段发现的真实问题，记录见
[`docs/缺陷记录.md`](docs/缺陷记录.md)。服务端 123 条接口用例在本轮首轮执行中
全部通过；这说明在当前测试集与实现范围内，暂未发现服务端功能缺陷——不意味着不存在，
测试范围和限制在测试报告中列明。

## 页面预览

| 学生点餐 | 食堂窗口工作台 |
|---|---|
| ![学生店铺列表](docs/screenshots/02-student-shops.png) | ![食堂窗口工作台](docs/screenshots/08-canteen-workbench.png) |
| 校内配送 | 运营数据总览 |
| ![校内配送任务](docs/screenshots/10-runner-tasks.png) | ![运营数据总览](docs/screenshots/13-admin-dashboard.png) |

更多截图（登录、加购、结算、订单详情、商家工作台、宿舍楼任务、移动端）：

* [`docs/screenshots/01-login.png`](docs/screenshots/01-login.png)
* [`docs/screenshots/03-student-shop-detail.png`](docs/screenshots/03-student-shop-detail.png)
* [`docs/screenshots/04-student-checkout.png`](docs/screenshots/04-student-checkout.png)
* [`docs/screenshots/05-student-orders.png`](docs/screenshots/05-student-orders.png)
* [`docs/screenshots/06-student-order-detail.png`](docs/screenshots/06-student-order-detail.png)
* [`docs/screenshots/07-student-order-completed.png`](docs/screenshots/07-student-order-completed.png)
* [`docs/screenshots/09-merchant-workbench.png`](docs/screenshots/09-merchant-workbench.png)
* [`docs/screenshots/11-dorm-open-tasks.png`](docs/screenshots/11-dorm-open-tasks.png)
* [`docs/screenshots/12-dorm-my-tasks.png`](docs/screenshots/12-dorm-my-tasks.png)
* [`docs/screenshots/14-mobile-student-shops.png`](docs/screenshots/14-mobile-student-shops.png)

## 快速开始

### 1. 运行演示环境

只要求 Python 3.11+，运行时无第三方依赖：

```bash
git clone https://github.com/ting-git055/campus-food-delivery.git
cd campus-food-delivery
python run.py
```

浏览器打开 <http://127.0.0.1:8800>，在登录页选择任意演示账号即可进入对应角色。
所有演示账号密码均为 `123456`。

| 角色 | 手机号 | 体验内容 |
|---|---|---|
| 学生 | `13800000001` | 浏览店铺、加购、结算、支付、取消、查看取餐码 |
| 食堂窗口 | `13900000001` | 接单、出餐 |
| 校外商家 | `13900000004` | 接单、标记骑手已到校门 |
| 校内配送员 | `13700000001` | 接取任务、送到宿舍楼下 |
| 宿舍送餐员 | `13600000001` | 接楼内任务、输入取餐码完成送达 |
| 管理员 | `13500000001` | 查看运营统计与最近订单 |

> 说明：`python run.py --reset` 可以重置本地演示数据库。

可选：生成一整套处于不同状态的演示订单（需先启动服务，且建议使用全新数据库）：

```bash
python scripts/seed_demo.py --base-url http://127.0.0.1:8800
```

### 2. 运行接口自动化测试

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

测试会自动启动服务端、为每条用例重置独立的数据库，并覆盖功能、权限、数据一致性、
幂等与并发场景。当前结果：**123 passed**。

如需重新生成 `evidence/test_results.json`：

```bash
# Windows PowerShell
$env:PYTEST_RESULTS_PATH = "evidence/test_results.json"
python -m pytest -q

# macOS / Linux
PYTEST_RESULTS_PATH=evidence/test_results.json python -m pytest -q
```

### 3. 运行 UI 冒烟（可选）

需要本机有 Microsoft Edge 并安装 Selenium：

```bash
python -m pip install -r requirements-ui.txt
# 另开终端运行服务
python run.py --db data/ui-smoke.db --reset

# 另开终端，用全新数据库执行 UI 冒烟
python scripts/ui_smoke.py --base-url http://127.0.0.1:8800
```

UI 冒烟会依次完成：学生登录 → 店铺加购 → 提交订单 → 支付 → 食堂接单 / 出餐 →
校内配送 → 宿舍楼送达（取餐码）→ 管理员统计校验 → 学生订单列表校验，共 9 个检查点。

### 4. 重新生成 Excel 测试用例

```bash
python -m pip install -r requirements-docs.txt
python scripts/build_test_artifacts.py
```

## 目录结构

```text
.
├── sut/                         # 被测系统（SUT）
│   ├── db.py                    # 表结构、演示数据、密码哈希
│   ├── server.py                # HTTP API + 静态页面服务
│   └── web/                     # 学生 / 窗口 / 商家 / 配送 / 楼长 / 管理员页面
├── tests/                       # pytest 接口自动化（123 条）
│   ├── conftest.py              # 启动服务、每用例重置数据库、结果收集
│   ├── helpers.py               # 登录、下单、履约流程辅助函数
│   └── test_*.py                # 7 个测试模块
├── scripts/                     # 演示数据、UI 冒烟、截图、Excel 生成
├── docs/                        # 测试计划、报告、缺陷、接口清单、截图
│   ├── screenshots/
│   └── 测试用例.xlsx
├── evidence/                    # 自动化与 UI 冒烟结果 JSON
├── .github/workflows/ci.yml     # GitHub Actions
├── run.py                       # 一键启动
└── README.md
```

## 项目亮点

* **业务建模能力：** 把“食堂窗口 + 校外商家到校门 + 校内接力 + 宿舍楼到门口”的复杂流程
  拆成 6 类角色、9 个订单状态、2 类配送任务，并据此设计测试场景。
* **测试设计：** 覆盖等价类、边界值、状态迁移、权限、幂等、并发、数据一致性、异常路径，
  而不是只测页面正常点击。
* **自动化工程：** 一套可一键运行的 pytest 套件（123 条），黑盒接口断言 + 数据库直查；
  测试之间独立重置数据，结果可重复。
* **并发专项：** 用线程屏障放大竞争，验证抢单唯一、库存不超卖、取消不重复回补、
  支付 / 送达不重复生效。
* **UI 冒烟：** Selenium 跨 5 个角色走完关键业务链路，并有页面截图与文档沉淀。
* **工程化：** GitHub Actions、测试证据文件、Excel 用例集、测试计划与报告；
  一条命令即可复现全部结果。

## 已知限制与测试边界

* 支付为模拟支付，不接入真实支付渠道；没有真实微信登录、地图定位、配送轨迹或短信。
* 被测系统使用 SQLite 单机事务；并发测试验证的是业务逻辑和事务边界，
  不等价于生产环境 MySQL / Redis / 消息队列下的并发表现。
* 原项目为竞赛作品、未实际上线运营；源码（含微信小程序客户端）未保留。本仓库的
  Web 演示端与接口服务是按业务流程重建的测试版本，不等同于原小程序客户端或原项目系统。
* 本轮未做系统性性能压测与安全渗透测试，后续可接入 JMeter、微信开发者工具自动化、
  契约测试和更完整的权限矩阵。
* 演示数据均为构造数据，不代表任何真实用户、商家或交易。

## License

MIT © 2026 Zhao Jiating
