# 缆迹入泥

在合成二维床面上练习虚拟放缆、触地、开沟和覆土。所有系数、模型和数据均为虚构，适用于离线教学。需要 Python 3.11+，从仓库根目录运行。

```bash
work=$(mktemp -d)
python3 -B -m cablelay --db "$work/demo.sqlite" init
python3 -B -m cablelay --db "$work/demo.sqlite" demo --case all
python3 -B -m cablelay --db "$work/demo.sqlite" show --scene joint-soil
python3 -B -m cablelay --db "$work/demo.sqlite" audit --scene joint-recover
python3 -B -m unittest discover -s tests -v
```

## CLI 与 JSON

所有写命令（`seed`、`deck`、`shape`、`bed`）使用 `--file FILE`。每个请求是 UTF-8 JSON 对象，公共字段为 `scene`（场景 ID）、`event`（场景内事件 ID）、`version`（预期版本）。ID 为非空文本。业务数字为 JSON 整数。未知字段、重复键及布尔冒充整数均触发协议错误。

| 命令 | 额外原始字段 | 判定与投影 |
|---|---|---|
| `init` | 无 | 建立数据库结构，可重复执行 |
| `seed` | `config`，并要求 `version: 0` | 冻结配置并求解初态。成功后版本为 1、状态为 `RUNNING`。初态计算拒绝时登记 `UNINITIALIZED` 和诊断，可审计，另用新场景初始化 |
| `deck advance` | `s,H,q` | 仅 `RUNNING`。船原位或向起点一格，`q≥0`，放缆后盘余减少 `q` |
| `deck hold` | 无 | `RUNNING` 转 `HOLD`，`generation` 加一 |
| `deck resume` | `generation` | 当前代次的 `HOLD` 用实际状态复验，通过后转 `RUNNING`，沿用原正式几何 |
| `deck recover` | `s,H,q,generation` | 当前代次的 `HOLD`，船原位或向固定端一格，`0<q≤L`。成功后盘余加 `q`、保留 `HOLD` 和代次 |
| `shape survey` | 几何台架填 `s,H,L`，联合场景只填公共字段 | 保存独立报告，联合场景取实际输入，报告事件不替换正式几何 |
| `bed cut` | `i,d` | 仅 `RUNNING`。对当前有支承并且未切的接地格开沟，产生保护格 |
| `bed fill` | `i,b` | 将堆土移入覆盖层，可在 `HOLD` 操作 |
| `bed scour` | `i,r` | 从覆盖层移出至累计冲失，可在 `HOLD` 操作 |
| `show --scene ID` | 无文件 | 显示现场、历史、当前正式几何与接地跨段 |
| `audit --scene ID` | 无文件 | 在内存重放，只读核对原库 |
| `demo --case all` | 无文件 | 执行所有独立台架和联合验收，固定场景及事件身份 |

`fixtures/*.json` 是可直接提交的原始种子。`fixtures/scenarios/*.json` 是演示的命令序列，每项依次为命令、额外字段和预期原因码。下例从空库独立验证沟机的悬跨拒绝，最后一条命令返回退出码 1。

```bash
python3 -B -m cablelay --db "$work/bench.sqlite" init
python3 -B -m cablelay --db "$work/bench.sqlite" seed --file fixtures/bed-failure.json
printf '%s\n' '{"scene":"bed-failure","event":"cut-check","version":1,"i":2,"d":4}' > "$work/cut.json"
python3 -B -m cablelay --db "$work/bench.sqlite" bed cut --file "$work/cut.json"
```

### 冻结配置

| 字段 | 含义与范围 |
|---|---|
| `mode` | `deck` 船上台架、`shape` 几何台架、`bed` 沟槽台架、`joint` 联合场景 |
| `N,a,J` | 格数 2–64，格宽 1–100 分米，最大悬垂跨数 1–min(16,N) |
| `z,m` | 节点高程 `N+1` 项与跨中高程 `N` 项，均在 −1000–1000 分米且 `2*m[i]≤z[i]+z[i+1]` |
| `s,H,L,M` | 船位 `0≤s<N`，导缆点高程 −1000–1000 分米，放出自然长 `0≤L≤M`，盘缆总长 1–100000 分米 |
| `B,w,k,Tmax` | 基准张力（牛）、长度和欠长系数（牛/分米）、张力上限（牛） |
| `Smax,Rmin,gmax` | 积缆上限、最小弯曲半径和最大跨中间隙（分米） |
| `f,Fmax,dmax,Ctarget` | `N` 项土阻（牛/分米）、牵引预算（牛）、最大切深及目标覆盖（等效分米） |

张力系数和其余阈值均为 0–100000，其中 `Tmax,Rmin,Fmax,dmax,Ctarget` 为正，`Ctarget≤dmax`。床高以向上为正，线路坐标 `i*a` 从起点指向固定端 `N`。格 `i` 连接节点 `i` 和 `i+1`，床高逐半格线性插值。每格土体是独立等截面格柱，土量以等效厚度计。

## 计算与拒绝顺序

1. 枚举 `t=s+1…min(s+J,N)`，令 `n=t−s`，悬垂采样 `y[s+j]=z[t]+(H−z[t])*((n−j)/n)^2`。顶端不高于触点时记 `TOP_NOT_ABOVE_TOUCH`。在触点前比较每个节点和跨中，等高亦判 `BED_INTERSECTION`。接地采样使用 `z[t…N]`。
2. 对每段长度平方 `a²+Δy²=p/q` 取最小非负整数 `u` 使 `u²q≥p`。分别累加悬垂 `G`、接地 `A`，得到 `D=G+A`、`e=L'−D`。按 `(|e|,t)` 选优。张力 `T=B+wG+k*max(0,−e)`，积缆 `S=max(0,e)`，集中在触点。内节点半径 `a²/abs(y[i+1]−2*y[i]+y[i−1])`，再与 `a²/S` 取最小；零分母记 `INF`。跨中间隙 `g=(z[i]+z[i+1])/2−m[i]`，`g>gmax` 标为悬跨。分数均用约分文本，整根是唯一取整。阈值等号通过，触点前净空要求严格为正。
3. 放缆与回收按状态、代次（回收）、船位、申请量、可用缆量、几何存在性、张力、积缆、半径、触点方向、保护格依次检查。对应原因码为 `INVALID_STATE`、`STALE_GENERATION`、`INVALID_MOVE`、`INVALID_QUANTITY`、`CABLE_SHORTAGE`、`NO_TOUCH`、`TENSION_LIMIT`、`SLACK_LIMIT`、`BEND_LIMIT`、`TOUCH_DIRECTION`、`PROTECTED_CELL`。前进的四种几何或受力拒绝自动停船，保留失败诊断和上次正式状态。放缆 `t'≤t`，回收 `t'≥t`，保护格必须仍在 `[t',N)`。盘余和放出自然长之和恒为 `M`。
4. 开沟检查状态、索引、切深、接地、支承、是否已切，再计算 `F=T+f[i]*d`。可能返回 `INVALID_STATE`、`INVALID_CELL`、`INVALID_DEPTH`、`NOT_GROUNDED`、`UNSUPPORTED_SPAN`、`ALREADY_CUT`、`TRACTION_LIMIT`。开沟初始化 `(P,C,E)=(d,0,0)`。只改变格柱内的落位，格边折线继续使用未扰动床面。
5. 维护检查 `INVALID_CELL`、`UNCUT`、`INVALID_QUANTITY`。回填 `0<b≤min(P,d−C)`，否则 `FILL_LIMIT`。回填把 `b` 从 `P` 移至 `C`。冲刷把 `min(r,C)` 从 `C` 移至 `E`。前后余额与转移量全记账，恒有 `P+C+E=d`。未开沟为 `UNCUT`，开沟为 `OPEN`，达到 `Ctarget` 为 `COVERED`，曾足覆且跌破阈值为 `REEXPOSED`。足覆或冲刷均保留保护。
6. 台架不匹配返回 `WRONG_BENCH`，未建成场景的后续操作返回 `UNINITIALIZED`。试验船位或自然长越界返回 `INVALID_TRIAL`。

### 版本、原子性与复算

请求按键排序规范化，`BEGIN IMMEDIATE` 下先查事件重用，再查版本。同请求重送返回原回执；异文返回 `EVENT_CONFLICT`；版本不符返回 `STALE_VERSION`；未登记场景返回 `UNKNOWN_SCENE`。成功和已判定业务拒绝各推进一次版本。事务原子提交回执、状态、构型候选、跨段和分录。生产处理器可通过 `Store.apply(..., before_commit=...)` 注入提交前故障，同一请求可重试。已提交的候选和跨段带事件身份，当前几何只由正式成功构型替换。`audit` 使用只读连接和一致性快照，将配置与规范请求在内存库中重放，按稳定顺序对比回执和各持久投影并报告首处差异。

退出码 0 为成功，1 为已记录的业务拒绝，2 为协议、事件或版本冲突、审计差异，3 为存储错误。普通响应为单个 JSON 对象，原因见 `reason`。

### 固定算例

- 初态 `s=1,H=16,L=42`，候选 `t=3` 的悬垂高程为 `16,4,0`，段长 `17,13`，接地长 `12`，得到 `G=30,D=42,T=32,R=18` 和盘余 `30`。移到 `s=0` 而不放缆时 `t=2,D=54,e=−12,T=68`，超过 40 而停船。过年代次拒绝，当前代次复验得 `32`。另提交放缆 `12` 得盘余 `18`、`t=2`、`T=32`。
- 格 2 切深 5 的牵引 `32+3*5=47` 超过 44，切深 4 恰为 44。开沟、回填 2、冲刷 2、再回填 2 的账分别是 `(4,0,0)`、`(2,2,0)`、`(2,0,2)`、`(0,2,2)`，每次总量 4，盘余 18。对照台架跨中床深 3，大于间隙阈值 2，切深 4 也会因悬跨被挡。
- 停船后回收 12、移回 `s=1` 会令 `t'=3,T=32`。已切沟库因格 2 受保护而保留盘余 18、触点 2、堆土 4。未切沟库用同一事件注入故障、重开并重试，盘余从 18 变为 30，触点更新至 3，仍为 `HOLD`。重复发送只返回原回执。
- 几何台架 `s=0,H=16,L=58` 选 `t=1`，`G=20,D=56,e=S=2,T=22`。触点半径为 `144/16=9`，积缆半径为 `144/2=72`，全局最小 9。半径下限 8 通过、10 拒绝。`L=60` 时积缆 4，优先报 `SLACK_LIMIT`。

## 后续范围

首版为单船、二维固定路线、单截面、单格独立土量和事件驱动静态快照。自然扩展包括横流三维侧偏与离线触地、波浪升沉的时序张力、异径接头弯曲、卷层半径与制动、分层切削阻力、跨格泥沙输运、敷后探测校准复测、多机组沟段交接。当前代码的边界对应虚拟教学模型。
