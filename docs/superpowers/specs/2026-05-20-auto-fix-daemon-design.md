# Auto-Fix Daemon — 設計文件

| | |
|---|---|
| 日期 | 2026-05-20 |
| 狀態 | 已核准(待 writing-plans) |
| 作者 | joseph |
| 管線 | Architecture / Feature SDD — brainstorming 階段產出 |

---

## 1. 背景與目標

各專案的 issue 統一發佈在一個 GitHub repo,但程式碼分散在多個 repo。

目標:建立一個本機背景常駐工具,當統一 repo 出現符合條件的 bug issue 時,
自動偵測、抓回對應 repo 的程式碼、修復、跑測試,通過後自動發佈 PR。

**核心限制**:全程不透過 Claude API key,以使用者本機登入的 Claude 訂閱帳號
(Pro/Max)身分執行。

## 2. 範圍

### In scope

- 輪詢統一 repo 的 issue,過濾出合格 bug issue。
- 由 issue label 經對應表解析出目標程式碼 repo。
- 在獨立暫存目錄 clone 目標 repo,呼叫 `claude` headless 進行修復與自我審查。
- orchestrator 確定性地跑測試當權威品質關卡。
- 通過則開 PR 並回 issue 留言;未通過則標記失敗並留言。
- 以 issue label 作為跨執行的狀態機,斷電重啟安全。

### Out of scope(本期不做)

- 自動合併 PR(PR 仍由人工審查、合併)。
- 非 bug 類 issue(功能需求、提問)的處理。
- 跨多個 repo 的關聯修復(一個 issue 只對應一個 repo)。
- Webhook 即時觸發(採輪詢)。
- 在 CI / 雲端執行(本期限定本機 LaunchAgent)。

## 3. 關鍵決策摘要

| 決策 | 結果 | 理由 |
|---|---|---|
| 執行環境 | 本機 Mac 背景常駐(macOS **LaunchAgent**) | 直接沿用本機訂閱登入態,零 token 管理 |
| Issue → Repo 對應 | 對應表,key = issue label | 最明確、不易誤判 |
| 觸發條件 | issue 同時有 `repo label` + `bug label` | 已 triage 過的真 bug 才出手 |
| 品質關卡 | 跑測試 + Claude 自我審查,未過不發 PR | 由 orchestrator 確定性把關,不靠 Claude 自述 |
| 權限隔離 | 每 repo 獨立暫存 clone 目錄,`acceptEdits` + 工具白名單 | 符合既有安全規則,不開 skip-permissions |
| Orchestrator 型態 | 方案 B:結構化管線,分階段驅動 | 品質關卡確定性執行、可除錯 |

## 4. 架構總覽

一個本機 Python daemon,由 macOS `launchd` 以 **LaunchAgent** 型態、
每 `poll_interval_seconds`(預設 300 秒)觸發一次。每次觸發為一個完整的
「輪詢 → 處理」循環,對每個合格 issue 依序跑一條 5 階段管線。

元件職責:

- **Poller** — 查統一 repo 的 issue、過濾候選。
- **Mapping** — 載入對應表,由 issue 的 repo label 解析目標 repo 資訊。
- **Workspace** — 管理每個 repo 的獨立暫存 clone 目錄。
- **Fixer** — 組 prompt、呼叫 `claude -p` 執行修復與自我審查。
- **Gate** — orchestrator 確定性地跑測試,作為權威品質結果。
- **Publisher** — `gh pr create` 並回 issue 留言。
- **State** — 以 issue label 實作的狀態機。

## 5. 檔案結構

```
auto-fix/
├── config/
│   ├── repos.yml          # 對應表:label → {clone_url, branch, test_command}
│   └── settings.yml       # 統一 repo、bug label 名、輪詢間隔、timeout
├── src/
│   ├── main.py            # 進入點:跑一次輪詢-處理循環
│   ├── poller.py          # 查統一 repo 的 issue、過濾候選
│   ├── mapping.py         # 載入 repos.yml、由 label 解析 repo
│   ├── workspace.py       # 獨立 clone 目錄的建立/更新/清理
│   ├── fixer.py           # 組 prompt、呼叫 claude -p
│   ├── gate.py            # 權威測試關卡(orchestrator 自己跑)
│   ├── publisher.py       # gh pr create + issue 留言
│   ├── state.py           # issue label 狀態機
│   └── shell.py           # gh / claude / git 的 subprocess wrapper(可被 stub)
├── workspaces/            # 每個 repo 的獨立暫存 clone(gitignore)
├── logs/                  # 每次執行 / 每個 issue 的 log(gitignore)
└── tests/
```

遵循 coding-style:多個小檔、單一職責,單檔 200–400 行為原則。

## 6. 5 階段管線

每個合格 issue 依序處理,一次一個(序列化,不併行)。

| # | 階段 | 做什麼 | 失敗時 |
|---|---|---|---|
| 1 | **Claim** | 貼 `auto-fix:wip` label 卡位,避免下一輪重做 | — |
| 2 | **Resolve** | 讀 repo label → 查 `repos.yml` 拿 clone URL / branch / 測試指令 | 查不到 / 多個 repo label → `auto-fix:failed` + 留言 |
| 3 | **Fix** | clone 到獨立目錄、開 `auto-fix/issue-<N>` 分支、呼叫 `claude -p`(`acceptEdits` + 工具白名單),讓它修復 + 自我審查 + 自行反覆跑測試 | timeout / claude 出錯 → `failed` + 留言 |
| 4 | **Gate** | orchestrator **獨立、確定性**地再跑一次測試指令,作為權威結果 | 未過 → `failed` + 留言(附 log 摘要),不 push |
| 5 | **Publish** | commit、push 分支、`gh pr create` 連結 issue、貼 `auto-fix:done` + 留言 PR 連結 | — |

**關鍵點**:階段 3 中 Claude 在 session 內可自行反覆改碼、跑測試;
階段 4 由 orchestrator 獨立重跑測試 —— 這道才是「未過不發 PR」的權威關卡,
不依賴 Claude 的自我宣稱。

## 7. 狀態機

以 issue label 作為唯一真相來源,斷電重啟安全。

```
(無 auto-fix label)  ──候選──▶  auto-fix:wip  ──┬──成功──▶  auto-fix:done   (PR 已開)
                                                └──失敗──▶  auto-fix:failed (需人工)
```

- **候選過濾條件**:有 `bug` label + 剛好一個 repo label + 無任何 `auto-fix:*` label。
- **崩潰回復**:`wip` 卡位後程式中途崩潰,issue 會卡在 `wip`。下一輪偵測到
  `wip` 超過 `stale_wip_minutes`(預設 60 分)→ 視為崩潰,移除 `wip` 重新排隊。
- **人工重跑**:移除 `auto-fix:failed` label,下一輪自動重新成為候選。

## 8. 錯誤處理

- 每個 issue 包在獨立 try/except,單一 issue 失敗不影響同批其他 issue。
- 失敗區分為兩類:

| 類型 | 例子 | 處理 |
|---|---|---|
| **暫時性** | clone 網路失敗、`gh` API rate limit、**訂閱額度耗盡** | 移除 `wip`、不貼 `failed`,下一輪 / 下個額度窗自動重試;rate limit 時退避 |
| **終結性** | 查不到對應 repo、`claude` timeout、測試未過、自我審查未過 | 貼 `auto-fix:failed` + 留言,等人工 |

- `claude -p` 設硬性 timeout(`claude_timeout_seconds`,預設 1200 秒),逾時 kill 並視為終結性失敗。
- 全程於獨立暫存目錄操作;失敗後清掉該 workspace 分支,不留垃圾。

## 9. 權限與隔離

階段 3 呼叫 `claude -p` 時:

- `--permission-mode acceptEdits`:自動接受檔案編輯。
- `--allowed-tools`:`Edit Read Grep Glob` 全開;`Bash` 僅放行該 repo 的
  測試 / 建置指令與唯讀 git。
- 非互動模式下,不在白名單的工具會直接被拒,Claude 以手上有的工具繼續 ——
  不會卡住等人。
- 隔離的本體是「每 repo 獨立暫存 clone 目錄」,不碰本機其他原始碼。
- 不使用 `--dangerously-skip-permissions`,符合既有安全規則。

## 10. 認證與執行環境

**Headless 呼叫**:`claude -p` 以使用者本機訂閱登入態執行,不需 API key
(已實測通過)。

**憑證儲存**:Claude 憑證存於 macOS 登入鑰匙圈(`login.keychain-db`),非檔案。
此事實決定 launchd 型態:

| | LaunchAgent(`~/Library/LaunchAgents/`) | LaunchDaemon(`/Library/LaunchDaemons/`) |
|---|---|---|
| 執行身分 | 使用者,於登入 session 內 | root / system |
| 可存取登入鑰匙圈 | ✅ | ❌ |
| 啟動時機 | 使用者**登入 Mac 時** | 開機時 |

→ **必須採用 LaunchAgent**。

**運作條件**:

- 使用者登入 Mac 期間,登入鑰匙圈解鎖 → daemon 的 `claude -p` 讀得到憑證。
- 螢幕鎖定不會鎖鑰匙圈 → 鎖屏期間仍照跑。
- 登出 / 關機 / 手動鎖鑰匙圈 → 停止。
- 一次性細節:第一次由 launchd 拉起的 `claude` 存取鑰匙圈,macOS 可能跳一次
  授權框;實作時手動觸發一次 launchd job 點掉即可。

**排程**:LaunchAgent plist,`StartInterval` = `poll_interval_seconds`。
以 lock file 防止前一輪未跑完就重疊觸發。plist 須明確指定 `PATH`,
確保找得到 `gh`、`claude`、`git` 及各 repo 測試指令所需的執行檔
(`node`、`gradle` 等)。

**訂閱額度**:daemon 與使用者互動式工作共用同一份 Pro/Max 額度
(5 小時窗 + 每週上限)。額度耗盡時 `claude -p` 失敗,歸類為暫時性失敗
(見第 8 節)。

## 11. 設定檔

```yaml
# config/repos.yml — 對應表
repos:
  project-a:                                  # issue label
    clone_url: https://github.com/org/project-a.git
    default_branch: main
    test_command: "npm test"
  project-b:
    clone_url: https://github.com/org/project-b.git
    default_branch: develop
    test_command: "./gradlew test"
```

```yaml
# config/settings.yml
unified_repo: org/issues
bug_label: bug
poll_interval_seconds: 300
claude_timeout_seconds: 1200
stale_wip_minutes: 60
labels:
  wip: auto-fix:wip
  done: auto-fix:done
  failed: auto-fix:failed
```

## 12. 測試策略

- **單元測試**:mapping 解析、狀態轉換、poller 過濾邏輯、gate 結果判讀。
- **可測性**:`gh` / `claude` / `git` 呼叫集中於 `shell.py` 一層 wrapper,
  測試時可 stub。
- **`--dry-run` 模式**:只輪詢 + 解析 + 印出「會做什麼」,不 clone / 修 / 開 PR。
- **端對端**:上線前在一個拋棄式測試 repo + 測試 issue 跑完整流程。
- 覆蓋率目標 80%(依 testing 規則)。

## 13. 待微調 / 已知風險

- **工具白名單範圍**:`Bash` 白名單過窄會限制 Claude 修復能力、過寬有安全風險;
  上線後需依實際 repo 測試 / 建置指令微調。
- **訂閱額度競用**:daemon 會吃掉部分互動式額度,需觀察實際用量。
- **首次鑰匙圈授權框**:見第 10 節,需手動點一次。

## 14. 未來擴充(非本期)

- Webhook 即時觸發(取代輪詢)。
- 遷移至 CI / 雲端執行(改用 `claude setup-token` 產生的 OAuth token)。
- 支援一個 issue 跨多 repo 的關聯修復。
- PR 被 review 後依回饋自動迭代。
