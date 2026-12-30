# Power BI cockpit: click-by-click guide

Power BI Desktop (free, Microsoft Store). Everything below is done once; after that,
new data only needs `python -m helixa_cockpit.export_parquet` and **Home > Refresh** in Power BI.

## Step 2: load the model (about 10 minutes)

### 2.1 Write the model script
In PowerShell, from the `phase7` folder:
```
py314 -m helixa_cockpit.export_parquet
py314 -m helixa_cockpit.powerbi_model
```
This writes `powerbi\helixa_model.tmdl` (the whole model as text: 22 tables, 28 relationships,
38 measures) and `powerbi\helixa_theme.json` (colours).

### 2.2 Open an empty report and switch off two automatic features
1. Open **Power BI Desktop**. On the start screen click **Blank report**.
   (If a sign-in window appears, close it: no account is needed.)
2. Click **File** (top left) > **Options and settings** > **Options**.
3. In the left list, under **CURRENT FILE**, click **Data Load**.
   - Under **Relationships**, untick **Autodetect new relationships after data is loaded**
     (our relationships come from the script; automatic ones would create conflicts).
   - Under **Time intelligence**, untick **Auto date/time** (we have our own date table, `dim_date`).
4. Click **OK**.

### 2.3 Paste the model script
1. On the far left of the window there is a vertical bar with 4 or 5 icons
   (Report, Table, Model, DAX query, **TMDL view**). Hover over them: click the one called **TMDL view**.
2. Open `phase7\powerbi\helixa_model.tmdl` with **Notepad** (right-click the file > Open with > Notepad).
   Press **Ctrl+A** then **Ctrl+C**.
3. Click inside the big empty editor of the TMDL view and press **Ctrl+V**.
4. Click **Apply** (button at the top of the editor). A green message says the changes were applied.
   If it shows an error instead: click **Show details**, copy the text of the Output pane and send it to me.

### 2.4 Load the data
1. Click the **Report view** icon (first icon of the left bar).
2. On the **Home** ribbon click **Refresh**. A small window lists the 22 tables loading (a few seconds).
   If a yellow bar says there are pending changes, click **Apply changes**.
3. Click the **Model view** icon (third icon). You see the tables and the lines between them:
   the facts (`fact_pnl`, `fact_variance`, ...) in the middle, the dimensions (`dim_...`) around them.
   You can drag the boxes to tidy up; it changes nothing.

### 2.5 Apply the colours
**View** ribbon > in the **Themes** group click the small arrow at the bottom right of the theme list >
**Browse for themes** > choose `phase7\powerbi\helixa_theme.json` > **Open**.

### 2.6 Check three numbers
1. Back in **Report view**. In the **Visualizations** pane (right), click the **Card** icon.
2. In the **Data** pane (far right), open `fact_pnl` > folder **2 Year to date** and tick **Actual YTD**.
   The card shows **524,358** (the H1 2027 actual result in EUR, same as Phase 6).
3. Click on an empty part of the page, add a second Card with **3 Full year > Budget FY**: **1,217,770**.
4. A third Card with **3 Full year > Landing FY**: **325,896**.

### 2.7 Save
**File** > **Save as** > go to `...\helixa-budget-showcase\phase7\powerbi\` > file name `helixa_cockpit` > **Save**
(Power BI adds `.pbix`).

## How the model is built

- **Parameter `DataFolder`**: the folder of the Parquet files. If you move the project:
  Home > Transform data (arrow) > **Edit parameters**.
- **Each table** reads its Parquet file with one Power Query line: `Parquet.Document(File.Contents(DataFolder & "\fact_pnl.parquet"))`.
- **Relationships**: always from a fact to a dimension, many-to-one, single direction. The key columns of
  the facts are hidden, so you always slice with the dimension (e.g. `dim_cost_center[cost_center_label]`).
- **Sort orders**: months by `period_key`, P&L lines by `line_order`, versions by `sort_order`, bridge steps by `step_order`.
- **Measures** live in `fact_pnl`, in numbered folders: 1 P&L, 2 Year to date, 3 Full year, 4 Revenue,
  5 Variances, 6 Budget cycle, 7 Operations, 8 Labels. Each has a description (hover over it).
  Results are signed like a P&L: revenue +, costs -, so `Actual` with nothing else = the result.

## Step 3: pages 1 and 2

### 3.0 Reload the updated model (the bridge and the reforecast now link to the company)
1. PowerShell, from `phase7`: `py314 -m helixa_cockpit.export_parquet` then `py314 -m helixa_cockpit.powerbi_model`.
2. Open `powerbi\helixa_cockpit.pbix`. **TMDL view** > if your old script is still there, click in it, **Ctrl+A**, **Delete**.
   Paste the new `helixa_model.tmdl` (Notepad, Ctrl+A, Ctrl+C, then Ctrl+V) > **Apply**.
3. **Report view** > **Home** > **Refresh**. In **Model view** the 5 tables `fact_bridge`, `fact_top_causes`,
   `fact_reforecast_...` now have a line to `dim_company`.

Words used below:
- **Visualizations pane** (right): the grid of chart icons. Under it, the **Build visual** tab (icon of a chart with a pencil)
  shows the wells (X-axis, Y-axis, Values ...); the **Format visual** tab (paintbrush) has the colours and texts.
- **Data pane** (far right): the tables. Measures have a calculator icon and sit in `fact_pnl`, in folders 1 to 8.
- **Filters pane** (between the page and the Visualizations pane; if hidden: **View** > **Filters**).
- To put a field in a well: drag it from the Data pane onto the well, or tick it.
- To make a **colour rule** on a value (used several times): Format visual > the colour setting > the **fx** button >
  Format style **Rules** > rule 1: *If value* `>=` `0` *Number* *and* `<=` `Max` > colour **#257de0** (blue);
  **+ New rule**: *If value* `>=` `Min` *and* `<` `0` *Number* > colour **#ec4647** (red) > **OK**.
  (Click the colour square > **More colours** > type the hex code.)

### 3.1 Page 1 "Overview"
1. Bottom left, double-click the tab **Page 1**, type `Overview`, Enter.
2. **Page filter 2027**: in the Data pane open `dim_date`, drag `fiscal_year` onto **Filters on this page**.
   Filter type **Basic filtering**, tick **2027**.
3. **Title**: **Insert** ribbon > **Text box**. Type `Helixa Aerospace - Budget 2027 cockpit`, size 20, bold. Place it top left.
4. **As-of date**: click an empty area of the page, Visualizations > **Card**. Data pane: `fact_pnl` > **8 Labels** > tick **As of**.
   It shows *Actuals to 06.2027*. Put it top right, small.
5. **Company slicer**: click an empty area, Visualizations > **Slicer**. Tick `dim_company` > `company_code`.
   Format visual > **Slicer settings** > **Options** > Style **Tile**. Nothing selected = the group (FR01 + US01).
6. **Five key figures** (one Card each, in a row under the title). For each: click an empty area > **Card** > tick the measure:
   | Card | Measure (folder) | Group value |
   |---|---|---|
   | Revenue YTD | Revenue Actual YTD (4 Revenue) | 7,082K |
   | Result YTD | Actual YTD (2 Year to date) | 524K |
   | Var vs budget YTD | Var YTD (2 Year to date) | -483K |
   | Landing full year | Landing FY (3 Full year) | 326K |
   | Landing vs budget | Landing vs Budget (3 Full year) | -892K |
   - Rename what the card shows: in the **Build visual** tab, double-click the measure name in the **Fields** well, type the card name.
   - Format visual > **Callout value** > **Display units**: **Thousands**, **Value decimal places** 0.
   - On the two variance cards (Var YTD, Landing vs Budget): Callout value > **Color** > **fx** > the colour rule.
7. **Monthly line chart** (left, big): click an empty area > **Line chart**.
   - **X-axis**: `dim_date` > `month_short`. **Y-axis**: `fact_pnl` > 1 P&L > **Budget**, **Actual**, **Forecast**.
   - Sort the months: **...** (top right of the visual) > **Sort axis** > **month_short**, then **...** > Sort axis > **Sort ascending**.
   - Format visual > **Lines** > **Colors**: Budget **#8a8a8a**, Actual **#257de0**, Forecast **#f47230**.
     Then **Lines** > *Apply settings to* **Series: Forecast** > **Line style**: **Dashed**.
   - Format visual > **Markers** > On. **General** > **Title** > text `Result by month (EUR): budget vs actual + forecast`.
   - You see the actual line stop in June and the dashed forecast continue from July, below the budget.
8. **Landing per company** (right): click an empty area > **Clustered bar chart**. **Y-axis**: `dim_company` > `company_name`.
   **X-axis**: **Budget FY** and **Landing FY**. Title `Full year: budget vs landing`.
   Colours: Budget FY **#8a8a8a**, Landing FY **#f47230**. FR01 895K -> 452K, US01 323K -> -126K.
9. **P&L matrix** (bottom): click an empty area > **Matrix**.
   - **Rows**: `dim_account` > `reporting_line`, then `account_label` under it.
   - **Values**: Actual YTD, Budget YTD, Var YTD, Var YTD %, Budget FY, Landing FY.
   - Filters pane > **Filters on this visual** > drag `dim_account` > `in_result`, tick **True** (hides the internal allocations, which net to 0).
   - Colour rule on Var YTD and Var YTD %: in the **Values** well click the small arrow next to **Var YTD** >
     **Conditional formatting** > **Font color** > Format style **Rules** (as above). Same for Var YTD %.
   - Rows are sorted Revenue, Material, ..., because `reporting_line` is sorted by `line_order`.
     Click **+** next to a line to see its accounts.
   - Check: Revenue 7,081,878 actual vs 7,536,556 budget, Var YTD -454,678.
10. **Ctrl+S**.

Try it: click **US01** in the slicer: every figure on the page now shows US01 only (result YTD -23K vs budget 216K).

### 3.2 Page 2 "Variance bridge"
1. Click **+** at the bottom (new page), rename it `Variance bridge`. Add the same page filter (fiscal_year = 2027).
2. Go back to **Overview**, click the slicer, **Ctrl+C**; on **Variance bridge** press **Ctrl+V**. A window asks
   whether to sync the slicer: click **Sync**. (Same selection on both pages.) Copy the title and the As-of card the same way.
3. **Waterfall** (top, wide): click an empty area > **Waterfall chart**.
   - **Category**: `fact_bridge` > `step`. **Y-axis**: `fact_pnl` > 5 Variances > **Bridge amount**.
   - Filters on this visual: drag `fact_bridge` > `step`, tick **Select all**, then untick **Actual result**
     (Power BI draws the end total itself).
   - **...** > **Sort axis** > **step**, then **...** > Sort axis > **Sort ascending** (budget first, FX last).
   - Format visual > **Data labels** > On, **Display units** Thousands. Title `Budget result -> actual result, year to date (EUR)`.
   - Colours come from the theme: blue = favourable, red = unfavourable, gray = **Total** (= the actual result).
     Power BI has no "starting total", so the first bar *Budget result* is drawn blue: that is normal.
   - Check (group): Budget result 1,007.6K, Sales volume & mix -329.7K, Volume effect on costs +72.8K, Sales price -43.9K,
     Material price -38.5K, Usage & scrap -6.8K, Machine efficiency -0.9K, Headcount -37.5K, Labour rate -31.0K,
     Other spending -68.5K, FX +0.7K, Total 524.4K.
4. **Top 10 causes** (bottom left): click an empty area > **Table**. Tick `fact_top_causes` > `rank`, `company_code`,
   `explanation`, `amount_eur`. Click the **rank** column header once to sort 1 to 10.
   Colour rule on amount_eur (arrow next to it in the **Columns** well > Conditional formatting > Font color).
   Format visual > **Column headers** / **Values**: text size 10. Widen the explanation column by dragging its header border.
5. **Causes by company** (bottom right): click an empty area > **Matrix**.
   **Rows**: `dim_variance_type` > `bridge_step`, then `cause`. **Columns**: `dim_company` > `company_code`. **Values**: **Variance**.
   Arrow next to Variance > **Conditional formatting** > **Background color** > Format style **Gradient**, tick **Add a middle color**:
   Minimum **Lowest value** #ec4647, Center **Number 0** #efefef, Maximum **Highest value** #257de0.
6. **Variances by month** (middle, optional if the page is full): **Stacked column chart**. **X-axis**: `dim_date` > `month_short`;
   **Y-axis**: **Favourable**, **Unfavourable**. Filters on this visual: `dim_date` > `is_ytd` = **True**.
   Colours: Favourable #257de0, Unfavourable #ec4647. Sort the axis by month_short ascending as in 3.1.
7. **Ctrl+S**.

### 3.3 Screenshots
For each page: **Windows + Shift + S** > drag a rectangle around the page > open the notification > **Save** (disk icon)
as `phase7\screenshots\page1_overview.png` and `page2_variance_bridge.png`.
