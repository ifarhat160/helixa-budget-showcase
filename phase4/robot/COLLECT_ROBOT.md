# Step 5: replies, the "Collect" robot, reminders

Return day, in 5 moves. Python thinks, UiPath only moves e-mails and files.

```
 1 Python   manager_simulator + simulate_replies  -> outbox\reply_list.csv     (the managers' answers)
 2 UiPath   Send robot (reply_list.csv)           -> 18 "Re: ..." e-mails in your Gmail
 3 UiPath   Collect robot (NEW)                   -> returns\*.xlsx + logs\collect_log.csv
 4 Python   collect                               -> read-back (BUD2027_V1) + outbox\followup_list.csv
 5 UiPath   Send robot (followup_list.csv)        -> 1 reminder (420200) + 1 correction (490300)
```

Time: about 1 hour the first time.

**Reminders from step 4 (they apply to every field below):**
- Type every value through **⊕ > Open in Expression Editor**. If you type directly in the box,
  Studio may save it as literal text (e.g. To became `New String(){"row(""to"").ToString"}`).
- Gmail **To** wants a list: `New String(){ ... }`.
- Gmail **Attachments**: `{LocalResource.FromPath( ... )}`.
- New PowerShell window? Run the alias again first:
  `Set-Alias py314 "$env:LOCALAPPDATA\Python\pythoncore-3.14-64\python.exe"`

---

## Part 1. Teach the Send robot to send ANY list (10 minutes)

Today the Send robot always reads `send_list.csv` and logs to `send_log.csv`. We give it two
**arguments** so the same robot also sends the managers' replies and the follow-ups.

1. Open the project `phase4\robot\HelixaBudgetSend` in Studio, open `Main.xaml`.
2. **Arguments** panel (bottom, next to Variables) > **Create Argument**, twice:

   | Name | Direction | Type | Default value |
   |---|---|---|---|
   | `in_ListFile` | In | String | `"send_list.csv"` |
   | `in_LogFile` | In | String | `"send_log.csv"` |

3. **Read CSV** > File path > ⊕ > Open in Expression Editor:
   `str_Phase4 + "\outbox\" + in_ListFile`
4. The **two Append Line** activities (Try and Catch) > File > Expression Editor:
   `str_Phase4 + "\logs\" + in_LogFile`
5. Save (Ctrl+S). With the default values nothing changes: it still sends `send_list.csv`.

To send another list: change the two **Default value** cells in the Arguments panel, run,
then put them back to `"send_list.csv"` / `"send_log.csv"`.

## Part 2. The managers answer (10 minutes)

PowerShell, in `phase4`:

```
py314 -m helixa_returns.manager_simulator
py314 -m helixa_returns.simulate_replies
```

Expected: `18 returned workbooks written to ...\simulated_returns`, then
`18 manager replies ready in ...\outbox\reply_list.csv` and
`First subject: Re: [TEST] [BUD2027][410100] Budget 2027 template - Usinage 5 axes`.

(No `--direct` this time: the files must travel by e-mail.)

If `returns\` already holds files from a `--direct` run, empty it first:
`Remove-Item returns\*.xlsx`. Otherwise the Collect robot's result is mixed with old files.

In Studio, Send robot: `in_ListFile` = `"reply_list.csv"`, `in_LogFile` = `"reply_log.csv"`. Run.
The message box shows your address and 18 e-mails: Yes.
Gmail: 18 e-mails "Re: [TEST] [BUD2027][...]", each with a filled workbook. Put the arguments back.

## Part 3. Build the Collect robot with IMAP (45 minutes)

**Why IMAP and not the Gmail connector:** the Integration Service "For Each Email" (Gmail
connection) listed 82 older e-mails but never the 18 budget replies, even with no filter.
The classic IMAP activity reads the mailbox directly and found them at once. IMAP needs a
Gmail **app password**.

### 3.1 Create a Gmail app password and store it outside the repository

An app password is a 16-letter password that only lets ONE program read your mail.
It is not your Google password, and you can delete it at any time.

1. Open https://myaccount.google.com/security, signed in as the Gmail that holds the replies.
2. **2-Step Verification** must be **On** (app passwords only exist with it).
3. Open https://myaccount.google.com/apppasswords, App name `Helixa collector`, **Create**.
4. Copy the 16 letters (Google shows them once).
5. Notepad > paste the 16 letters, nothing else > save as
   `C:\Users\you\gmail_app_password.txt`.
   This folder is NOT in the Git repository, so the password never goes to GitHub.

### 3.2 Project and variables

Studio > **New Project > Process**: name `HelixaBudgetCollect`, location
`C:\helixa-budget-showcase\phase4\robot`, language **VB**. Open `Main.xaml`.

| Name | Type | Default |
|---|---|---|
| `str_Phase4` | String | `"C:\helixa-budget-showcase\phase4"` |
| `str_AppPassword` | String | |
| `list_Mails` | List(Of System.Net.Mail.MailMessage) | |
| `str_CostCenter` | String | |
| `int_Saved` | Int32 | `0` |
| `int_Skipped` | Int32 | `0` |

### 3.3 Read the app password

Activity **Read Text File**: File `"C:\Users\you\gmail_app_password.txt"`,
output `str_AppPassword`. Then **Assign** `str_AppPassword` = `str_AppPassword.Trim().Replace(" ", "")`.

### 3.4 Get the e-mails (Get IMAP Email List)

Activity **Get IMAP Email List** (classic Mail activity, "Get IMAP Mail Messages" in older versions):
- **Use Integration Service: No**
- Server `"imap.gmail.com"`, Port `993`, SecureConnection **SslOnConnect**
- Email: your Gmail address (⊕ > Expression Editor, in quotes). Password: `str_AppPassword`
- Mail folder: `"Inbox"`
- Top / limit: `50`. TimeoutMS: `300000` (5 minutes: Gmail is slow to send 50 mails with files)
- Only unread messages: **Yes**. Mark as read: **Yes** (a second run does not take the same replies)
- Output Messages: `list_Mails`

### 3.5 Loop: which loop?

Activity **For Each** (the generic one, NOT "For Each Email"):
- List of items: `list_Mails`, item name `CurrentEmail`
- **TypeArgument** (Properties panel): `System.Net.Mail.MailMessage`

Inside the loop:

1. **Assign** `str_CostCenter` =
   ```
   System.Text.RegularExpressions.Regex.Match(CurrentEmail.Subject, "\[BUD2027\]\[(\d{6})\]").Groups(1).Value
   ```
2. **If**, condition:
   ```
   CurrentEmail.Subject.Trim().ToLower().StartsWith("re:") AndAlso str_CostCenter <> ""
   ```
3. **Then** > **Try Catch**:
   - Try:
     - **Save Attachments**: Message `CurrentEmail`, Folder path `str_Phase4 + "\returns"`, Filter `"*.xlsx"`
     - **Append Line**: File `str_Phase4 + "\logs\collect_log.csv"`, Text
       ```
       Now.ToString("yyyy-MM-dd HH:mm:ss") + "," + str_CostCenter + "," + CurrentEmail.Subject.Replace(",", " ") + ",saved,"
       ```
     - **Assign** `int_Saved` = `int_Saved + 1`
   - Catch `System.Exception`: **Append Line**, same file, Text
     ```
     Now.ToString("yyyy-MM-dd HH:mm:ss") + "," + str_CostCenter + "," + CurrentEmail.Subject.Replace(",", " ") + ",failed," + exception.Message.Replace(",", " ").Replace(vbCr, " ").Replace(vbLf, " ")
     ```
4. **Else**: **Assign** `int_Skipped` = `int_Skipped + 1`

### 3.6 After the loop, run

**Log Message** (Info): `"Collect robot finished: " + int_Saved.ToString + " replies saved, " + int_Skipped.ToString + " other e-mails skipped"`

Run (F6). Expected: `18 replies saved`, and 18 `BUD2027_*.xlsx` in `phase4\returns`.
Second run: `0 replies saved` (they are read now).

`returns\` is ignored by Git (step 6): the returned files are simulated data, rebuilt by the robots.

## Part 3 B. Without UiPath: the same job in Python (optional)

For a PC without UiPath: `py314 -m helixa_returns.gmail_collect` does what the Collect robot does
(save the .xlsx of the "Re: ... [BUD2027][cc]" replies into `returns\`, mark them read, write
`logs\collect_log.csv`). It uses the same app password file `C:\Users\you\gmail_app_password.txt`
and the Gmail address in `config.json` (`gmail_address`, or `test_recipient`).
`--all` also takes replies already marked as read.

## Part 4. Read back and prepare the follow-ups (5 minutes)

```
py314 -m helixa_returns.collect
```
Expected:
```
Files read: 18  accepted: 17  rejected: 1

2 follow-up e-mails ready in ...\outbox\followup_list.csv
cost_center       kind   subject
     420200   reminder   [TEST] [BUD2027][420200] Reminder: budget 2027 template due 18.12.2026 - Qualité et CND
     490300 correction   [TEST] [BUD2027][490300] Please correct and resend your budget 2027 file
```
The reminder only appears from 16.12.2026 (2 days before the deadline). Before that date, try
`py314 -m helixa_returns.collect --today 2026-12-16`.

Then `py314 -m helixa_returns.read_returns` shows the same V1 result as in step 2: **919 k EUR vs 1,237 k**.

## Part 5. Send the follow-ups (5 minutes)

Send robot: `in_ListFile` = `"followup_list.csv"`, `in_LogFile` = `"followup_log.csv"`. Run: 2 e-mails.
Gmail: the reminder (template attached) and the correction (lists `row 12: month 1: 'see e-mail' is not
a number`, with 490300's file attached). Put the arguments back.

Run `py314 -m helixa_returns.collect` again: no follow-up for 420200 / 490300 today (already sent).

## If something goes wrong

| What you see | Why | Fix |
|---|---|---|
| `0 replies saved` the first time | Replies already marked read (by a run or by you) | Mark the 18 "Re:" e-mails unread in Gmail, or set Only unread messages to No |
| Timeout on Get IMAP Email List | 50 mails with attachments take time | TimeoutMS `300000`; lower the limit |
| `Authentication failed` | App password wrong or with spaces, or 2-Step Verification off | Re-create the app password, check the text file holds only the 16 letters |
| Error on `CurrentEmail.Subject` | For Each TypeArgument is Object | Set TypeArgument to `System.Net.Mail.MailMessage` |
| Files land in `returns\returns` | Folder path typed twice | `str_Phase4 + "\returns"` only |
| `Files read` is more than 18 | Old or renamed files still in `returns\` | `Remove-Item returns\*.xlsx`, run the Collect robot again |
