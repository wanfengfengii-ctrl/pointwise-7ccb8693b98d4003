# 青汀触读课堂

教师编订触读练习，学员按固定题版领提示并交答。短时断联时，练习台可兑现已装载离线单；教师台在补齐实揭记录后，按正式原执封存收课件。

## 运行

使用 Python 3.11 标准库。在项目根目录运行完整正常回归和演示。

```sh
python3 -B check_project.py
python3 -B -m tests.test_workflow
```

`check_project.py` 依次运行 `tests/` 全部回归、`exchange_cases.V1Cases`（原服务两种结果对照）和 `exchange_cases.ExchangeCases`（置换新请求、失答重开复领与原收课），任一失败即以非零退出。置换场景也可单独运行：

```sh
python3 -B -m unittest -v exchange_cases.V1Cases
python3 -B -m unittest -v exchange_cases.ExchangeCases
python3 -B -m unittest -v tests.test_exchange_contract
python3 -B exchange_demo.py
```

演示在测试临时目录创建两个 SQLite 库，通过本机 HTTP 办理课堂流程，最后打印含实际计算及原件复领结果的 `POINTWISE_SCENARIO`。各节点也可以在项目根目录分别运行。

```sh
python3 -B -m practice.http --db practice.sqlite --desk desk-a --port 8081
python3 -B -m teacher.http --db teacher.sqlite --desk desk-a --practice-port 8081 --port 8080
```

两端只绑定 `127.0.0.1`，供信任的本机课堂操作者使用。固定单由操作者从教师台交给练习台，学员使用练习台的装载确认和揭示应答。重开时使用相同数据库和练习台编号。样例可用教师台 `/seed` 初始化，也可在服务启动前运行 `python3 -B -m lessons.seed --db teacher.sqlite`。重复初始化保留已有草稿、题版和题次。

## 教师台 JSON HTTP

所有入口使用 POST 和 JSON 对象。样例题版为 `touch-v1`，草稿为 `touch`，选项依次是甲、乙、丙、丁。`ab` 保留甲乙，`abc` 保留甲乙丙，`acd` 保留甲丙丁，`abd` 保留甲乙丁，`ad` 保留甲丁。

| 路径 | 请求字段 | 结果 |
| --- | --- | --- |
| `/seed` | `{}` | 返回新补齐的草稿和题版编号 |
| `/draft/save` | `draft` | 保存草稿对象，字段为 `draft_id,title,answers,correct,hints`，`hints` 以提示号为键，值含 `text,candidates` |
| `/draft/read`、`/proof` | `draft_id` | 读取草稿或生成校样 |
| `/publish` | `draft_id,edition_id` | 按校样发行固定版本。相同内容和版号可复领 |
| `/edition` | `edition_id` | 读取教师使用的固定题版 |
| `/start` | `attempt_id,learner_id,edition_id` | 开题并固定学员和版号 |
| `/history` | `attempt_id` | 读取题次、原题版和正式作答 |
| `/issue` | `attempt_id,offer_id,desk_id,options` | 核对两项提示后签出 `ticket`，`options` 为两个不同的提示号 |
| `/hint` | `attempt_id,request_id,hint_id` | `issued`、`pending` 或 `rejected`，正式首执字段为 `receipt`，教师可读 `branches` 核对本次计算 |
| `/offer` | `attempt_id,offer_id` | 读取该单在教师台的 `pending` 或 `resolved` 状态 |
| `/reconcile` | `attempt_id,offer_id` | 向绑定练习台查询并采纳已经固定的结果 |
| `/return` | `attempt_id,offer_id,request_id` | 向练习台办理交回，返回正式 `outcome` 或 `pending` |
| `/answer` | `attempt_id,answer_id` | 首次正式交答或同参复领 |
| `/seal` | `attempt_id,request_id` | `pending` 或 `sealed`，每题次一份收课件 |
| `/lookup` | `attempt_id,request_id` | 按原号读取在线、依原单查询、归还或收课结果 |
| `/exchange` | `action,attempt_id,request_id`；`prepare` 另带 `offer_id,stop_hint_id,online_hint_id` | 单项置换的 `prepare`/`confirm`/`cancel`/`status`，契约见 [EXCHANGE.md](EXCHANGE.md) |

## 练习台 JSON HTTP

| 路径 | 请求字段 | 结果 |
| --- | --- | --- |
| `/load` | `ticket` | 幂等装载，确认只含原题次、原单号和两个提示号 |
| `/reveal` | `attempt_id,offer_id,request_id,hint_id` | 产生或复领所选提示的原实揭和内容 |
| `/result` | `attempt_id,offer_id` | 读取教师核对用的固定结果，尚无结果时为 `pending` |
| `/surrender` | `attempt_id,offer_id` | 已实揭时交还原实揭，否则固定未揭归还 |

开课时可先向 `/seed` 送 `{}`，再用 `attempt_id=t1, learner_id=learner-1, edition_id=touch-v1` 开题。给 `/issue` 送题次 `t1`、单号 `o1`、台号 `desk-a`、两项 `abc,acd`，取应答里的 `ticket` 并装载。尚未查实实揭时申请在线提示 `abd`，两支分别保留甲乙和甲丁，应直接签出。练习台揭示 `acd`，教师用 `/reconcile` 查实。交答后用 `/seal` 收课，用相同题次和收课号查询。这套请求也由演示实际执行。

## 状态与错误

* 校样拒绝未知、空或遗漏正确答案的候选，重复编号只计一次。候选始终按固定题版顺序给出。已正式揭示的提示共同约束后续签发。未结离线单的每项实揭选择独立检查，各支都至少保留两个候选时签出，部分满足时待核，均不满足时拒绝。无未结单时检查正式提示与当前申请。
* 每题次同时最多一张未结单。单据提交后才可交付，未装载的离线单可先复领并装载，再办理实揭或归还。离线单实揭与未揭归还互斥，归还后重装载仍不能首次揭示。教师台收到匹配的正式结果才结清，普通未揭观测或断联保持待核。
* 原号在题次内按业务类型绑定。待核的在线申请同参重投会重新核对，已签或已拒的原申请保留原结果；业务条件变化后可另号申请。首次交答后停止新提示签发，已有正式首执仍可复领，待核在线申请终止，离线单仍须结清。收课只列正式在线和实揭原件，在线按申请号、离线按原单号分别排序。
* 业务办理状态使用 HTTP 200。字段、题库内容或选择不合法为 422，记录未知为 404，原号异参、已有另一张在办单或操作违反固定结果为 409。查单可读原件或待核状态。错误应答含 `status` 和 `error`。

## 单项置换（/exchange）的裁决归属与截止点

补发「甲或乙」类置换时，教师台在题次内用办理号（`request_id`）跟进一单，完整字段与示例见 [EXCHANGE.md](EXCHANGE.md)。两台继续各用原库：教师库保存置换阶段与正式线上首执，练习库保存装载单、本地实揭/归还固定结果和停换标记，互不共库。

**裁决归属。** `/exchange` 的全部裁决只在教师台作出并以教师库事务为准：预备的候选闸门（计入既有正式提示后，拟签提示与停换项合看少于两个候选、与保留项合看至少两个）、`pending → prepared` 的核清、`confirm` 的签出与终局、`cancel` 的撤销与终局、失格冲突（`conflict`）均由教师台判定。练习台不裁决置换，只执行三类本地固定事实：原单装载、`/reveal` 首揭或复领、`/surrender` 未揭归还，以及教师台经内部交接写入的停换标记（`/exchange/stop`、`/exchange/release`，仅绑定本机台号原单）。跨台结果仍只经原有 `/result`、`/reconcile` 匹配采纳。

**截止点。**

* `prepare` 受理即在教师库写入 `pending` 置换号并触发本题次暂停；练习台不可达、原单未装妥或结果未明时，应答为 HTTP 200 与 `pending`，同号同参续办会重新核清，核清且停换标记装妥后转 `prepared`。
* `confirm` 的截止点是教师台同一事务内把置换置为 `confirmed`、并把普通格式的正式线上首执写入 `online_requests` 的提交时刻；提交后练习台停换项升级为永久停用。该应答即使在中转中丢失，重开或同号 `status`/`confirm` 都复领同一张 `receipt`，不会第二次签出。`confirmed` 之后的 `cancel` 以及撤销提交后才到达的迟到 `confirm` 一律 409，且迟到确认绝不签出。
* `cancel` 的截止点是教师台事务把置换置为 `cancelled` 的提交时刻；随后教师台通知练习台删除该项临停标记，同号 `cancel` 重放会再次通知。撤销只恢复「仍未结原单」上的停换项：若原单已实揭或已普通交回，练习台的固定结果继续按原终局办理（已归还单仍返回 `offer_already_returned`），已结原单不复活。
* 练习台侧的截止点是本地结果事务：停换标记先提交时，停换项的首次 `/reveal` 返 409（临停与永久停用同口径），另一项不受影响、断联仍可凭原单首揭；某项实揭先提交时，该实揭原执即为固定事实，预备/续办按失格返 409 并在 `status` 可见冲突，实揭原执仍可凭原号复领、核对并入收课。

**暂停与资格。** 置换处于 `pending`/`prepared` 期间，本题次新的 `/hint` 签发、新的 `/issue` 发单和首次 `/answer` 交答返 409；已有首执、已发单和已固定结果仍可按原号复领。`confirmed`/`cancelled`/`conflict` 为终局，暂停解除。确认后普通线上资格只核仍能首揭的保留选项与已核实正式提示（含本次签出的线上原执和已采纳的实揭原执），永久停用项不再进入分支。收课口径不变：只收正式线上原执与实际首揭原执，普通题次、旧题版与旧册流程照常。
