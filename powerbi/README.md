# EconSight — Power BI Integration

A Power BI report on the Canadian economy for small businesses, stored as a Power BI Project
(PBIP), so the model, DAX and pages are readable text that can be reviewed in Git.

| Page | Question it answers |
|---|---|
| Executive summary | How is the economy doing, and what changed? |
| Score drivers | Which indicators lift or drag the health score? |
| Forecasts and borrowing | What comes next, and what would a loan cost? |

![Executive summary](screenshots/executive-summary.png)
![Score drivers](screenshots/score-drivers.png)
![Forecasts and borrowing](screenshots/forecasts-borrowing.png)

No Windows? [Read the report as a PDF](EconSight.pdf). The PDF and images show data to November 2026;
refreshing the report loads the latest.

## Opening the Report

1. Install [Power BI Desktop](https://powerbi.microsoft.com/desktop) (free, Windows only)
2. Copy the `powerbi` folder to a short local path, such as `C:\EconSight`
3. Open `EconSight.pbip` and click **Refresh**. If asked how to sign in to the data source, choose **Anonymous**

No database credentials needed. The report connects to the public API endpoints.

## Data Model

A star schema: four fact tables share the same date and indicator tables.

```mermaid
erDiagram
    Date ||--o{ Observations : ""
    Date ||--o{ "Score History" : ""
    Date ||--o{ "Score Drivers" : ""
    Date ||--o{ Forecasts : ""
    Indicator ||--o{ Observations : ""
    Indicator ||--o{ "Score Drivers" : ""
    Indicator ||--o{ Forecasts : ""
    "Forecast Model" ||--o{ Forecasts : ""
```

- **Long, not wide:** Power Query unpivots the indicators, so one set of measures covers all ten series.
- **Different release dates:** GDP is quarterly, so each indicator uses its own latest month.
- **What-if inputs:** loan amount, years and bank margin feed the payment measures.
- **Documented measures:** every measure has a description, shown when you hover over it.
- **`BaseUrl` parameter:** points the whole model at another API, such as a local one.

## Data Sources

| Query | Endpoint | Content |
|---|---|---|
| Indicators | `/api/export/indicators.csv` | 12 macro series, full history |
| HealthScore | `/api/export/health-score.csv` | Composite health score history |
| Score drivers | `/api/export/score-drivers.csv` | How far each indicator is from its average, by month |
| Forecasts | `/api/export/forecasts.csv` | VAR/XGBoost forecasts with P10/P90 bands |

## Live Endpoints

Base URL: `https://econsight-production.up.railway.app`

- `GET /api/export/indicators.csv` — full history of 12 macro series (GDP, CPI, unemployment, etc.)
- `GET /api/export/health-score.csv` — composite health score history
- `GET /api/export/score-drivers.csv` — what lifts or drags the health score each month
- `GET /api/export/forecasts.csv` — VAR/XGBoost forecasts with P10/P90 scenario bands

## Connecting in Power BI Desktop

1. **Get Data** → **Web**
2. Paste the endpoint URL
3. Power BI detects CSV automatically → **Load**
4. Set `period_date` column type to **Date**
5. Set numeric columns to **Decimal Number**
6. Click **Refresh** on any schedule to get latest data

## Connecting in Other BI Tools

These endpoints work identically in:

| Tool | Connection method |
|---|---|
| **Excel** | Data → From Web → paste URL |
| **Tableau** | Web Data Connector → paste URL |
| **IBM Cognos Analytics** | Manage → Data server connections → REST → paste URL |
| **Google Looker Studio** | Custom connector → CSV URL |
