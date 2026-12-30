# Robot 1 "Send": build it in UiPath Studio, click by click

The robot does ONE simple job: read `outbox\send_list.csv` (written by Python in step 3)
and send one Gmail per row, with the template attached, then write a line to
`logs\send_log.csv`. All the decisions (who, subject, text, test mode) were taken by Python.

```
 Python (step 3)                 UiPath "Send"                       Python (step 4)
 robot_setup  ──> send_list.csv ──> confirm ─> for each row ─> Gmail ──> send_log.csv ──> send_log
                                              (try / catch)  (+ log line)               (who got what)
```

Time: about 45 minutes the first time.

## 0. Before you start

In PowerShell, from the `phase4` folder:

```
py314 -m helixa_returns.robot_setup --limit 2
```

You should see `2 e-mails ready`. **Start with 2 e-mails**, not 19: if something goes wrong, you get 2 test e-mails, not 19.

## 1. Create the project

1. UiPath Studio > **New Project > Process**.
2. Name: `HelixaBudgetSend`. Location: `C:\helixa-budget-showcase\phase4\robot`.
   Description: `Phase 4: e-mails the budget templates listed in outbox\send_list.csv`.
3. Language: **VB** (the expressions below are VB). Click **Create**.
4. Open `Main.xaml`.

## 2. Variables (Variables panel at the bottom, scope Main Sequence)

| Name | Type | Default |
|---|---|---|
| `str_Phase4` | String | `"C:\helixa-budget-showcase\phase4"` |
| `dt_SendList` | DataTable (System.Data.DataTable) | |
| `str_Recipients` | String | |
| `btn_Answer` | String | |
| `int_Sent` | Int32 | `0` |
| `int_Failed` | Int32 | `0` |

## 3. Read the send list

Activity **Read CSV** (search "Read CSV"):
- File path: `str_Phase4 + "\outbox\send_list.csv"`
- Has headers: ticked. Delimiter: Comma. Encoding: `utf-8` (accents in names).
- Output DataTable: `dt_SendList`

## 4. Safety check: ask before sending

Activity **Assign**: `str_Recipients` =
```
String.Join("; ", dt_SendList.AsEnumerable().Select(Function(r) r("to").ToString).Distinct())
```

Activity **Message Box**:
- Text: `"Send " + dt_SendList.Rows.Count.ToString + " e-mails to: " + str_Recipients + " ?"`
- Buttons: **YesNo**. Chosen button (output): `btn_Answer`.

Activity **If**: condition `btn_Answer = "No"`. In **Then**: activity **Terminate Workflow**
(reason `"Cancelled by user"`). Leave Else empty.

In test mode the box must show only YOUR address. If you see anything else, click No.

## 5. Loop on the rows

Activity **For Each Row in Data Table**: DataTable `dt_SendList`, item name `row`.

Inside it, activity **Try Catch**.

### 5a. Try: send the e-mail

Use the SAME Gmail activities as your Smart AP robot (open Smart AP to check which one):

**Case A, Integration Service (Gmail connector, a "Connection" dropdown on the activity)**
Activity **Send Email** (Gmail):
- Connection: your Gmail connection from Smart AP
- To: `row("to").ToString`
- Subject: `row("subject").ToString`
- Body: `row("body_html").ToString`, body type / "Is body HTML": **HTML** (ticked)
- Attachments: `row("attachment").ToString`.
  If the field refuses a text path, add a **Resource For Local Path** activity just before
  Send Email (path `row("attachment").ToString`, output `res_File`) and put `res_File` in Attachments.

**Case B, "Use Gmail" container + "Send Email" (Mail activities)**
Put the For Each Row INSIDE one **Use Gmail** activity (account = your Gmail), then the
Send Email activity with the same To / Subject / Body (HTML) / Attachments as above.
**Untick "Save as draft"**: it is ticked by default, and then nothing is sent.

After Send Email, still in Try:

Activity **Append Line**:
- File: `str_Phase4 + "\logs\send_log.csv"`
- Text:
```
Now.ToString("yyyy-MM-dd HH:mm:ss") + "," + row("cost_center").ToString + "," + row("to").ToString + ",sent,"
```

Activity **Assign**: `int_Sent` = `int_Sent + 1`

Activity **Delay**: `00:00:02` (2 seconds between e-mails: Gmail does not like bursts).

### 5b. Catch: log the problem, go on with the next row

In the Catches section: **Add new catch** > `System.Exception`. Inside:

Activity **Append Line**: same file, Text:
```
Now.ToString("yyyy-MM-dd HH:mm:ss") + "," + row("cost_center").ToString + "," + row("to").ToString + ",failed," + exception.Message.Replace(",", " ").Replace(vbCr, " ").Replace(vbLf, " ")
```

Activity **Assign**: `int_Failed` = `int_Failed + 1`

## 6. Summary

After the loop, activity **Log Message** (level Info):
```
"Send robot finished: " + int_Sent.ToString + " sent, " + int_Failed.ToString + " failed"
```

## 7. Run it

1. **Debug > Run file** (or Ctrl+F6). Click Yes in the box.
2. Check Gmail: 2 e-mails `[TEST] [BUD2027][410100] ...` and `[410200]`, each with its Excel file.
3. In PowerShell:
   ```
   py314 -m helixa_returns.send_log
   ```
   Expected: 410100 and 410200 `sent`, then `sent: 2`.
4. If both are fine: `py314 -m helixa_returns.robot_setup` (no `--limit`), run the robot again
   (19 e-mails), then `py314 -m helixa_returns.send_log` should end with `sent: 19`.
   410100 and 410200 show `attempts 2`: they were sent in the first try too, that's expected.

## If something goes wrong

| What you see | Why | Fix |
|---|---|---|
| Nothing in Gmail, no error | "Save as draft" ticked (case B) | Untick it, look in Gmail Drafts |
| `failed, Could not find file` in the log | send_list.csv is from another folder | Run `robot_setup` again on this PC |
| Connection error | Gmail connection expired | Studio > Integration Service > reconnect Gmail |
| Accents look wrong (`QualitÃ©`) | Read CSV encoding | Set Encoding to `utf-8` |
| Message box shows another address | config.json | Fix `test_recipient`, run `robot_setup` again |
