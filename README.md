# jlc-auto-signin

嘉立创每日自动签到 + 立创商城「超级会员日」签到提醒。

每天中午 12:00（东八区）由 GitHub Actions 自动运行，结果通过 [PushPlus](https://www.pushplus.plus/) 推送到微信。脚本只用 Python 标准库，无需安装任何第三方依赖。

## 功能

| 脚本 | 作用 | 推送规则 |
|---|---|---|
| `jlc_sign_local.py` | 嘉立创每日签到：查询金豆余额 → 执行签到 → 第 7 天自动领取 8 金豆券 | 每次运行都推送一条结果（成功 / 已签到 / 失败） |
| `super_sign_reminder.py` | 抓取 [超级会员日](https://activity.szlcsc.com/super.html) 页面上的签到日期区间，判断今天是否在区间内 | 在东八区日期区间 `[开始日, 结束日)` 内才推送「超级会员日签到」提醒；不在区间内不推送；抓取或解析失败也会推送错误信息 |

## 目录结构

```
.
├── .github/workflows/daily-signin.yml   # GitHub Actions：每天东八区 12:00 运行
├── jlc_sign_local.py                    # 嘉立创每日签到
├── super_sign_reminder.py               # 超级会员日签到提醒
├── .env.example                         # 本地配置示例
├── .gitignore                           # 忽略 .env 等
├── LICENSE                              # AGPL-3.0
└── README.md
```

## 部署到 GitHub Actions

1. 把本仓库推送到 GitHub（公开或私有均可）。
2. 进入仓库 **Settings → Secrets and variables → Actions → New repository secret**，添加两个 Secret：

   | Secret 名称 | 说明 | 获取方式 |
   |---|---|---|
   | `JLC_TOKEN` | 嘉立创 AccessToken | 打开 [m.jlc.com](https://m.jlc.com) 登录，F12 → Network 任意请求 → 请求头 `X-JLC-AccessToken` 的值（模拟手机抓包更稳；不要手动退出登录，否则 token 会失效） |
   | `PUSHPLUS_TOKEN` | PushPlus 推送 token | 微信扫码登录 [pushplus.plus](https://www.pushplus.plus/)，在「一对一推送」页面复制 token |

3. 进入 **Actions** 页面，启用 workflow。之后每天东八区 12:00 自动运行，也可以在 Actions 页面点 **Run workflow** 手动触发一次。
4. 本地已有改动需要提交时：

   ```bash
   git add -A
   git commit -m "feat: 每日签到 + 超级会员日提醒 + GitHub Actions"
   git push
   ```

### 定时说明

- workflow 里的 cron 为 `0 4 * * *`（UTC），对应东八区 **每天 12:00**。GitHub Actions 的 cron 使用 UTC，切勿直接写成 `0 12 * * *`。
- GitHub 的 schedule 触发可能会有几分钟到几十分钟的延迟，属正常现象。
- 公开仓库连续 60 天没有任何提交活动，GitHub 会自动停用定时 workflow；届时到 Actions 页面重新 Enable 即可。

## 本地运行

需要 Python 3.8+，无第三方依赖。

```bash
# 1. 配置 token（.env 已被 .gitignore 忽略，不会被提交）
cp .env.example .env
# 编辑 .env，填入 JLC_TOKEN 和 PUSHPLUS_TOKEN

# 2. 运行
python jlc_sign_local.py              # 签到 + 推送
python super_sign_reminder.py         # 会员日提醒判断
```

配置读取顺序：**环境变量优先**（GitHub Secrets 注入的值优先），未设置时读取脚本同目录的 `.env`。

### 测试参数

`jlc_sign_local.py`

| 参数 | 说明 |
|---|---|
| `--no-push` | 只签到，不推送 |

`super_sign_reminder.py`

| 参数 | 说明 |
|---|---|
| `--date YYYY-MM-DD` | 用指定日期模拟「今天」，测试区间判断 |
| `--no-push` | 只检查，不推送 |
| `--url URL` | 替换抓取地址（测试失败分支） |

## 逻辑说明

### 嘉立创签到（`jlc_sign_local.py`）

1. `GET https://m.jlc.com/api/appPlatform/center/assets/selectPersonalAssetsInfo`（请求头 `X-JLC-AccessToken`）→ 取 `customerCode`、`integralVoucher`（当前金豆）。
2. `GET https://m.jlc.com/api/activity/sign/signIn?source=3` → 签到。返回「已经签到」则记为今日已签到。
3. `status > 0` 且 `gainNum` 非 0 → 获得金豆；`gainNum` 为 0/空（第 7 天）→ 调 `receiveVoucher` 领取 8 金豆。
4. 结果经 PushPlus 推送，标题「嘉立创签到汇总」。接口失败时重试 3 次（间隔递增）。

### 超级会员日提醒（`super_sign_reminder.py`）

1. 抓取 `https://activity.szlcsc.com/super.html` 静态 HTML，提取
   `<div class="sign-in-date">11月30日-12月11日</div>`（页面里中间可能夹 `<!-- -->` 注释，解析时会去掉）。
2. 按东八区（UTC+8）当天日期判断，**前闭后开**：`开始日 <= 今天 < 结束日`。
   例如区间 `11月30日-12月11日`：11 月 30 日 ~ 12 月 10 日推送，12 月 11 日不推送。
3. 页面日期不带年份，按离今天最近的年份窗口推断，跨年区间（如 `12月20日-1月10日`）会自动把结束日放到下一年。
4. 命中时推送：标题「超级会员日签到」，内容「会员日当天（11月30日-12月11日），记得去签到！」+ 活动页链接 + 推送时间。
5. 页面抓取失败或找不到日期元素时，同样推送标题「超级会员日签到」的错误信息（含失败原因、时间、链接），并将退出码置为 1。

## 安全提示

- `JLC_TOKEN`、`PUSHPLUS_TOKEN` 均为敏感凭证，只放在 `.env`（本地）或 GitHub Repository Secrets 中，**不要写进脚本或 README**。
- 如果 token 曾经被提交或外泄，请立即在对应平台重置。

## License

[AGPL-3.0](LICENSE)。签到流程与接口调用参考 [Foticing/LC-AutoSign](https://github.com/Foticing/LC-AutoSign)（MIT License）实现，并改用 PushPlus 推送。
