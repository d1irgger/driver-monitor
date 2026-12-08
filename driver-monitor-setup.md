# 驱动更新监控 · 部署与运维手册

> 架构：GitHub Actions 抓取比对 + 微信测试号推送 + **点卡片确认后更新基线**（Cloudflare Worker）
> 最后更新：2026-12-03

监控对象：NVIDIA RTX 5070 显卡驱动 / AMD B650 芯片组驱动 / MSI B650M 主板 BIOS。
每 8 天检查一次，有新版本推微信；**你点卡片确认后**，云端才把基线刷新为最新值。

---

## 0. 它怎么跑

```
每天 10:00（北京）  GitHub Actions cron 唤醒
   │
   ├─ check.py 读 baseline.json 的 last_check
   │     ├─ 距上次不到 8 天 → 直接退出（不抓、不推）
   │     └─ 满 8 天 → 抓 NVIDIA / AMD / MSI
   │              ├─ 有变化 → 发微信（旧 → 新，卡片带确认链接）
   │              │           基线不动，last_check 前进 8 天
   │              └─ 无变化 → 只把 last_check 写成今天
   │
你在微信里点卡片
   └─ 打开 ack.20863532.xyz（Cloudflare Worker）
        └─ 校验 token → 调 GitHub API 触发 update_baseline.yml
             └─ 云端重新抓取 → 覆盖 baseline.json → 自动 commit
```

设计要点：

- **基线只在你点击后才更新**，避免某次抓错版本污染基线。
- 你不点，8 天后会再提醒一次同样的变化（不会天天轰炸）。
- 检查周期是"距上次 ≥ 8 天"，漏跑能自愈。
- 失败原因写进 `baseline.json` 的 `debug` 字段，不用翻日志。

---

## 1. 前置清单

| # | 需要什么 | 在哪里拿 | 填到哪 |
|---|---|---|---|
| 1 | 微信测试号 appID / appsecret / OPENID / 模板 ID | 微信公众平台接口测试号 | GitHub Secrets |
| 2 | GitHub **私有**仓库 `driver-monitor` | github.com | — |
| 3 | GitHub PAT（`repo` + `workflow`） | Settings → Developer settings | Worker 环境变量 |
| 4 | 域名 `20863532.xyz`（已在 Spaceship 购买） | spaceship.com | — |
| 5 | Cloudflare 账号 | cloudflare.com | — |
| 6 | NVIDIA `psid`/`pfid` | 已给出：`131` / `1070` | GitHub Secrets |

额度：私有仓库每月 2000 分钟 Actions，这套约 120 分钟/月；Cloudflare Worker 免费版每天 10 万次请求。

> **私有仓库没问题**：Actions 分钟计入 2000/月（够用）；官方"60 天无活动停用定时任务"只针对公开仓库；
> 而且这套每 8 天都会提交一次 `baseline.json`，仓库一直有活动。

---

## 2. 微信测试号（约 3 分钟）

1. 打开「微信公众平台接口测试帐号」，扫码登录。
2. 记下顶部 **appID**、**appsecret**。
3. 下拉到「测试号二维码」，扫码关注，右侧用户列表里复制你的**微信号**（即 OPENID）。
4. 下拉到「模板消息接口」→「新增测试模板」：
   - 模板标题：`硬件驱动更新提醒`
   - 模板内容（两行，严格照抄）：
     ```
     更新详情：{{content.DATA}}
     提示：{{tip.DATA}}
     ```
   - 提交后复制**模板 ID**。

> 模板消息接口只对认证服务号开放，个人主体只能注册订阅号，所以用测试号（免注册、长期有效、只能发给自己）。
> 模板内容必须完全一致，多一个空格就会 `errcode 40037`。

---

## 3. GitHub 仓库与 PAT（约 5 分钟）

**3.1 建仓库**

新建 **Private** 仓库 `driver-monitor`，勾 `Add a README file`（默认分支 `main`）。

**3.2 建 Token（给 Worker 用）**

直接打开：

```
https://github.com/settings/tokens/new?scopes=repo,workflow&description=driver-monitor
```

- Expiration：`No expiration`
- 确认 `repo`、`workflow` 都勾上
- Generate → 复制 `ghp_...`（只显示一次）

> `Developer settings` 只在个人账号的 Settings 里，仓库页面的 Settings 里没有。

---

## 4. 域名托管到 Cloudflare（约 10 分钟 + 等待）

### 4.1 概念速览

| 概念 | 是什么 |
|---|---|
| 域名 | `20863532.xyz` |
| 子域名 | `ack.20863532.xyz`（我们实际用的） |
| NS（名称服务器） | 决定谁来回答"这个域名指向哪里" |
| 解析记录 | NS 里的 A / CNAME 条目 |

要做的就一件事：**把那边的 NS 换成 Cloudflare**，之后 CF 就能给 Worker 签证书。

> 不需要 ICP 备案（Cloudflare 服务器在境外）。

### 4.2 在 Spaceship 改 NS

1. 登录 [spaceship.com](https://www.spaceship.com) → `Launchpad` 或 `Domain Portfolio`
2. 点 `20863532.xyz` **域名本身**（不是右边的 Manage 按钮）
3. 找 `Nameservers` / `名称服务器` / `DNS Servers`（可能在详情页下部，或在 `Advanced`/`Settings` 标签里）
4. 点 `Change` / `Edit` / 铅笔 → 选 **Use custom nameservers**
5. 填 Cloudflare 给的两条（下一步拿到），例如：

   ```
   tegan.ns.cloudflare.com
   tadeo.ns.cloudflare.com
   ```

6. `Save`

**找不到时的三个办法**：页面 `Ctrl+F` 搜 `nameserver`；切到 `Advanced` 标签；域名列表行内 `⋯` 菜单。

> 改 NS 只需做一次。之后 Spaceship 的 DNS 面板作废，所有解析都在 Cloudflare 管。

### 4.3 在 Cloudflare 添加站点

1. [cloudflare.com](https://cloudflare.com) → `Add a site` → 输入 `20863532.xyz`
2. 选 **Free** 计划 → Continue（扫描 DNS 记录时直接 Continue）
3. 页面给出两条 NS，回到 4.2 第 5 步填进去

### 4.4 等待生效

```powershell
nslookup -type=NS 20863532.xyz
```

返回 `*.ns.cloudflare.com` 即生效；CF 后台站点状态从 `Pending` 变 **`Active`**（一般 10 分钟~几小时）。

> 24 小时仍 Pending：核对 NS 是否与 CF 显示的一字不差；检查注册邮箱里的 ICANN 验证邮件是否点过。

---

## 5. Cloudflare Worker：确认服务（约 10 分钟）

### 5.1 创建 Worker

`Workers & Pages` → `Create` → `Start with Hello World!` → 名字 **`driver-ack`** → `Deploy`。

进入 `Edit code`，清空默认代码，粘贴：

```javascript
const NAMES = {
  nvidia: "NVIDIA RTX 5070 显卡驱动",
  amd: "AMD B650 芯片组驱动",
  msi: "MSI B650M 主板 BIOS",
};

const NEEDED = ["ACK_SECRET", "GH_OWNER", "GH_REPO", "GH_PAT"];

const BTN = "display:inline-block;padding:15px 34px;background:#07c160;color:#fff;"
  + "border-radius:10px;text-decoration:none;font-size:18px;font-weight:600";

function esc(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function page(inner, status) {
  return new Response(
    `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>驱动基线确认</title></head>
<body style="font-family:-apple-system,'PingFang SC',sans-serif;padding:24px;line-height:1.8;font-size:17px;color:#222">
${inner}</body></html>`,
    { status: status || 200, headers: { "Content-Type": "text/html; charset=utf-8" } }
  );
}

// 把链接里的 d=nvidia~600.00~621.47|amd~... 渲染成表格
function detailTable(d) {
  if (!d) return "<p style='color:#999'>（本次链接未携带版本详情）</p>";
  const rows = d.split("|").map((item) => {
    const p = item.split("~");
    const name = NAMES[p[0]] || p[0];
    return `<tr>
      <td style="padding:10px 12px;border-bottom:1px solid #eee">${esc(name)}</td>
      <td style="padding:10px 12px;border-bottom:1px solid #eee;color:#888">${esc(p[1] || "无")}</td>
      <td style="padding:10px 12px;border-bottom:1px solid #eee;font-weight:700;color:#c00">${esc(p[2] || "")}</td>
    </tr>`;
  }).join("");
  return `<table style="border-collapse:collapse;width:100%;font-size:15px;margin:18px 0">
    <tr style="background:#f6f6f6;text-align:left">
      <th style="padding:10px 12px">项目</th>
      <th style="padding:10px 12px">旧版本</th>
      <th style="padding:10px 12px">新版本</th>
    </tr>${rows}</table>`;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const token = url.searchParams.get("token") || "";
    const d = url.searchParams.get("d") || "";
    const base = `?token=${encodeURIComponent(token)}&d=${encodeURIComponent(d)}`;

    if (!env.ACK_SECRET || token !== env.ACK_SECRET) {
      return page("<h2>❌ 无效的确认链接</h2>", 403);
    }

    if (url.searchParams.get("debug")) {
      const rows = NEEDED.map(
        (k) => `<li>${k}：${env[k] ? "已设置" : "缺失"}</li>`
      ).join("");
      return page(`<h3>环境变量检查</h3><ul>${rows}</ul>`);
    }

    // —— 第一次打开：显示完整信息 + 按钮，不执行任何操作 ——
    if (url.searchParams.get("confirm") !== "1") {
      return page(
        "<h2>确认更新驱动基线？</h2>" +
        "<p style='color:#666'>检测到以下更新。确认后云端会重新抓取三个来源，并覆盖 " +
        "<code>baseline.json</code>（约 1 分钟）。</p>" +
        detailTable(d) +
        `<p style="margin:26px 0"><a href="${base}&confirm=1" style="${BTN}">✅ 确认更新</a></p>` +
        "<p style='color:#999;font-size:14px'>不是本人操作就直接关掉本页，不会有任何变更。</p>"
      );
    }

    // —— 点了按钮才走到这里 ——
    const api =
      `https://api.github.com/repos/${env.GH_OWNER}/${env.GH_REPO}` +
      `/actions/workflows/update_baseline.yml/dispatches`;

    let last = "";
    for (let i = 0; i < 3; i++) {
      try {
        const r = await fetch(api, {
          method: "POST",
          headers: {
            Authorization: `Bearer ${env.GH_PAT}`,
            Accept: "application/vnd.github+json",
            "User-Agent": "ack-worker",
            "Content-Type": "application/json",
          },
          body: JSON.stringify({ ref: "main" }),
        });
        if (r.status === 204) {
          return page(
            "<h2>✅ 确认成功</h2>" +
            "<p>云端正在把基线更新为最新版本，约 1 分钟后完成。</p>" +
            detailTable(d) +
            "<p style='color:#999;font-size:14px'>可以关闭本页了。</p>"
          );
        }
        last = `HTTP ${r.status}: ${(await r.text()).slice(0, 200)}`;
      } catch (e) {
        last = String(e);
      }
      await new Promise((res) => setTimeout(res, 1000));
    }

    return page(`<h2>❌ 触发失败</h2><p>${last}</p>`, 500);
  },
};
```

点 `Deploy`。

### 5.2 配 4 个环境变量

Worker → `设置` → `变量和密钥` → 添加（都选 **Secret**）：

| Key | Value |
|---|---|
| `ACK_SECRET` | 32 位随机串 |
| `GH_OWNER` | 你的 GitHub 用户名 |
| `GH_REPO` | `driver-monitor` |
| `GH_PAT` | 第 3 步的 `ghp_...` |

生成随机串：

```powershell
-join ((48..57) + (65..90) + (97..122) | Get-Random -Count 32 | ForEach-Object { [char]$_ })
```

### 5.3 绑定子域名

Worker → 顶部 **`域`** 标签 → **`自定义域`** → `添加` → 输入：

```
ack.20863532.xyz
```

约 1~2 分钟，状态变为 **活动**。

**如果提示 "没有区域匹配" 或 "externally managed DNS records"**，改用路由方式（二选一即可）：

1. `20863532.xyz` → `DNS` → 添加记录：类型 `A`、名称 `ack`、内容 `192.0.2.1`、**代理开启（橙色云）**
2. Worker → `域` → `路由` → `添加路由`：区域选 `20863532.xyz`，路由填 `ack.20863532.xyz/*`，Worker 选 `driver-ack`

> 不要自己手动给 `ack` 加 CNAME 去配自定义域，会冲突；自定义域是由 CF 自动创建的。

### 5.4 验证

```powershell
curl.exe -s -D - -o NUL "https://ack.20863532.xyz?token=你的ACK_SECRET&debug=1"
```

期望：

```
HTTP/1.1 200 OK
Content-Type: text/html; charset=utf-8
```

**必须没有 `Content-Disposition`**（有它就会变成下载文件）。
浏览器打开同一地址应看到四项「已设置」。

再打开不带 `debug` 的地址（这是微信卡片点开后的样子）：

```
https://ack.20863532.xyz?token=你的ACK_SECRET
```

应看到「确认更新驱动基线？」+ 一张三列表格（项目 / 旧版本 / 新版本）+ 绿色「✅ 确认更新」按钮，
**此时还没有触发任何操作**。点按钮后才会跳到「✅ 确认成功」。

---

## 6. 仓库文件（4 个 + 2 个 workflow）

### 6.1 `baseline.json`

```json
{
  "nvidia": "",
  "amd": "",
  "msi": "",
  "last_check": ""
}
```

### 6.2 `requirements.txt`

```
requests
playwright
```

### 6.3 `check.py`

完整代码见仓库根目录 `check.py`（本地 `driver-monitor/check.py`）。可调参数：

| 常量 | 含义 | 当前值 |
|---|---|---|
| `TARGET_START_DATE` | 首次检查日 | `2026-12-08` |
| `CHECK_INTERVAL_DAYS` | 周期（天） | `8` |
| `NVIDIA_PSID` / `NVIDIA_PFID` | RTX 5070 接口 ID | `131` / `1070` |
| `MSI_URLS` | 主板支持页 | `msi.cn` → 退 `msi.com` |
| `AMD_URLS` | AMD 官网 | 中/英两版 |

关键逻辑：

- `normalize()`：先压成纯版本号再比对，避免误报。
- `fetch_nvidia()`：官方 JSON 接口，2 域名 × 5 组参数逐个试。
- `fetch_amd_official()`：`requests` 直连 amd.com；失败回退微星「驱动程序」页签。
- `fetch_msi_board()`：微星页面无 table，读整页文本；BIOS 与 Chipset 各取一次。
- `send_wechat()`：带 `url` 参数，卡片点开就是确认页。
- `schedule` 模式**只推送不改基线**；`update_baseline` 模式才写基线（由 Worker 触发）。
- 手动触发（`GITHUB_EVENT_NAME=workflow_dispatch`）强制运行，用于测试。

### 6.4 `.github/workflows/schedule_check.yml`

```yaml
name: Scheduled Driver Check

on:
  schedule:
    - cron: '0 2 * * *'        # UTC 02:00 = 北京时间 10:00
  workflow_dispatch:

permissions:
  contents: write
concurrency:
  group: baseline-write
  cancel-in-progress: false

jobs:
  check:
    runs-on: ubuntu-latest
    timeout-minutes: 20
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: '3.11'
          cache: 'pip'

      - uses: actions/cache@v4
        with:
          path: ~/.cache/ms-playwright
          key: pw-chromium-${{ runner.os }}

      - name: Install dependencies
        run: |
          pip install -r requirements.txt
          playwright install --with-deps chromium

      - name: Run check
        env:
          FORCE: ${{ github.event_name == 'workflow_dispatch' && '1' || '0' }}
          WX_APPID: ${{ secrets.WX_APPID }}
          WX_SECRET: ${{ secrets.WX_SECRET }}
          WX_OPENID: ${{ secrets.WX_OPENID }}
          WX_TEMPLATE_ID: ${{ secrets.WX_TEMPLATE_ID }}
          ACK_URL: ${{ secrets.ACK_URL }}
          ACK_SECRET: ${{ secrets.ACK_SECRET }}
          NVIDIA_PSID: ${{ secrets.NVIDIA_PSID }}
          NVIDIA_PFID: ${{ secrets.NVIDIA_PFID }}
        run: python check.py schedule

      - name: Commit baseline
        run: |
          git config user.name "github-actions[bot]"
          git config user.email "github-actions[bot]@users.noreply.github.com"
          git add baseline.json
          if git diff --cached --quiet; then
            echo "baseline 无变化，跳过提交"
          else
            git commit -m "chore: update baseline"
            git pull --rebase --autostash
            git push
          fi
```

### 6.5 `.github/workflows/update_baseline.yml`

```yaml
name: Update Baseline

on:
  workflow_dispatch:

permissions:
  contents: write
concurrency:
  group: baseline-write
  cancel-in-progress: false

jobs:
  update:
    runs-on: ubuntu-latest
    timeout-minutes: 20
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: '3.11'
          cache: 'pip'

      - uses: actions/cache@v4
        with:
          path: ~/.cache/ms-playwright
          key: pw-chromium-${{ runner.os }}

      - name: Install dependencies
        run: |
          pip install -r requirements.txt
          playwright install --with-deps chromium

      - name: Refresh baseline
        env:
          NVIDIA_PSID: ${{ secrets.NVIDIA_PSID }}
          NVIDIA_PFID: ${{ secrets.NVIDIA_PFID }}
        run: python check.py update_baseline

      - name: Commit baseline
        run: |
          git config user.name "github-actions[bot]"
          git config user.email "github-actions[bot]@users.noreply.github.com"
          git add baseline.json
          if git diff --cached --quiet; then
            echo "baseline 无变化，跳过提交"
          else
            git commit -m "chore: baseline refreshed by user confirm"
            git pull --rebase --autostash
            git push
          fi
```

---

## 7. GitHub Secrets（8 个）

| Name | 值 |
|---|---|
| `WX_APPID` | 测试号 appID |
| `WX_SECRET` | 测试号 appsecret |
| `WX_OPENID` | 你的 OPENID |
| `WX_TEMPLATE_ID` | 模板 ID |
| `ACK_URL` | `https://ack.20863532.xyz`（**不带 token、不带结尾斜杠**） |
| `ACK_SECRET` | 与 Worker 变量**逐字符一致** |
| `NVIDIA_PSID` | `131` |
| `NVIDIA_PFID` | `1070` |

> `psid` 是"RTX 50 系列"，`pfid` 才是"RTX 5070"。两个都填 131 会得到 `Driver Download not found`。
> 换显卡时查：
> ```
> https://www.nvidia.com/Download/API/lookupValueSearch.aspx?TypeID=2
> https://www.nvidia.com/Download/API/lookupValueSearch.aspx?TypeID=3&ParentID=131
> ```

---

## 8. 首次初始化

1. Actions → `Update Baseline` → `Run workflow`
2. 等 1~2 分钟变绿
3. 打开 `baseline.json`，期望：

```json
{
  "nvidia": "621.47",
  "amd": "8.xx.xx.xxx",
  "msi": "7E30v1F3",
  "last_check": "2026-12-03"
}
```

有 `debug` 字段说明某来源失败，里面写着原因。

> 先跑通初始化再等定时，否则第一次定时检查会把空基线当成"全新版本"推送。

---

## 9. 端到端验收（10 分钟）

1. 把 `baseline.json` 的 `nvidia` 改小（如 `600.00`），提交
2. Actions → `Scheduled Driver Check` → `Run workflow`（**不要点 Re-run jobs**）
3. 日志应出现：

```
运行模式: schedule | 事件: workflow_dispatch | 强制: True
本次抓取: {'nvidia': '621.47', 'amd': '...', 'msi': '7E30v1F3'}
推送结果: {'errcode': 0, 'errmsg': 'ok', ...}
```

此时 `baseline.json` 的 `nvidia` **仍是 600.00**（因为还没点卡片），`last_check` 变成今天。

4. 微信收到卡片：

```
更新详情：
• NVIDIA RTX 5070 显卡驱动
  旧 600.00 → 新 621.47
提示：更新完成后，请点击本消息卡片自动刷新云端基线。
```

5. **手机切 4G（关 WiFi）** 点卡片 → 看到「确认更新驱动基线？」+ 版本对比表格 → 点绿色「✅ 确认更新」→ 显示「✅ 确认成功」
6. 等 60 秒，Actions 多一次 `Update Baseline`（绿色），`baseline.json` 的 `nvidia` 恢复 `621.47`

七步全过才算上线。

---

## 10. 上线后维护

| 想做什么 | 怎么改 |
|---|---|
| 改周期（14 天） | `check.py` 的 `CHECK_INTERVAL_DAYS = 14` |
| 改每天判断时间 | cron 用 UTC；北京 21:00 → `0 13 * * *` |
| 临时停掉 | Actions → 左栏 workflow → 右上 `...` → Disable workflow |
| 立刻检查一次 | Actions → `Scheduled Driver Check` → Run workflow |
| 基线被改乱 | 手动跑 `Update Baseline` |
| 换显卡 / 主板 | 改 `check.py` 的 URL、`NAMES`、正则，以及 `psid`/`pfid` |
| 换域名 | 改 Worker 自定义域 + GitHub Secret `ACK_URL`，代码不用动 |
| 看是否健康 | `baseline.json` 没有 `debug`，三个值都是版本号 |

---

## 11. 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| 日志只有「未到周期…退出」 | 走了周期判断 | 确认 `check.py` 有 `GITHUB_EVENT_NAME == "workflow_dispatch"` 强制逻辑 |
| 改了代码但日志还是旧的 | 点了 `Re-run jobs` | 改点 `Run workflow` |
| `NVIDIA … Success=0` | `psid`/`pfid` 错 | 核对 `131` / `1070` |
| `AMD 官网纯 HTTP 取不到` | 机房 IP 被 amd.com 拦 | 自动回退微星「驱动程序」，不影响 |
| `MSI 未匹配到 BIOS 版本` | 页面改版 | `debug` 里有正文片段，照着重调正则 |
| 微信 `errcode 40037` | 模板 ID 错 / 模板不是测试号建的 | 重建模板 |
| 微信 `errcode 40003` | OPENID 无效 | 重新扫码关注 |
| 微信 `errcode 40001` | appsecret 错 | 重新复制 |
| 卡片里没有链接 | `ACK_URL` 没配 | 补 Secret 后重跑 |
| 点卡片提示「没有区域匹配」 | 自定义域没绑成功 | 改用「路由」方式（5.3） |
| 点卡片白屏 | 用的是 `*.workers.dev` | 改成 `ack.20863532.xyz` |
| 点卡片显示 403 | `ACK_SECRET` 不一致 | Worker 变量与 Secret 逐字符核对 |
| 点卡片显示 `HTTP 404` | 仓库名 / workflow 名不对 | 核对 `GH_OWNER`/`GH_REPO`/`update_baseline.yml` |
| 点卡片显示 `HTTP 401` | PAT 权限不足 | 重建 PAT，勾 `repo`+`workflow` |
| 点了却一直没更新 | Worker 日志看 dispatch 结果 | Cloudflare → Worker → `日志` |
| `git push` non-fast-forward | 两个 workflow 撞车 | 已加 `concurrency`，重跑 |

---

## 附录 A：为什么不用阿里云 FC / 腾讯云 SCF

两家的免费默认域名都会给响应**强制加 `Content-Disposition: attachment`**，点开确认链接会直接下载文件而不是显示页面。
这是平台级反滥用措施，函数代码改不掉。只有绑自定义域名才能绕开——既然已经买了域名，就直接用 Cloudflare Worker 了，
它默认就能正常返回 HTML。

## 附录 B：想改成"推送即自动更新"

如果哪天不想再点卡片（比如觉得麻烦）：

1. `check.py` 的 `main()` 里，推送后加三行把新值写回 `baseline`：
   ```python
   for u in updates:
       baseline[u["key"]] = u["new"]
   ```
   （`updates` 里的字典需要带 `key` 字段）
2. `send_wechat()` 的 `url` 传空字符串
3. 其余不用动，Worker 和域名可以先留着

代价：万一某次抓错版本，会带着错误基线跑到下次检查；好处是收到通知就是已更新。

## 附录 C：邮件推送替代方案

微信测试号如果哪天不可用，可以换成邮箱（同样不需要域名）：用 QQ/163 邮箱的 SMTP + 授权码，
在 `check.py` 里加一个 `send_mail()`，`main()` 里把 `send_wechat(...)` 换掉即可。
注意个人邮箱发信容易进垃圾箱，首次配置后记得把发件人加进白名单。
