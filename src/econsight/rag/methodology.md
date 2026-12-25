# EconSight methodology

## Economic health score
The economic health score summarises Canadian economic conditions as one number from 0 to 10. A score of 5 means the indicators are, on balance, at their average since 2018. Higher is healthier. The dashboard labels 7 and above strong, 5 to 7 moderate, and below 5 weak. It is an equal-weight average of eight indicators and is updated monthly. It does not use the VAR, XGBoost or Monte Carlo forecasts. Its lowest reading was in October 2022, when inflation was high and interest rates were rising quickly.

## How each indicator affects the health score
Each indicator is compared with its own history and given a fixed direction. Faster yearly GDP growth raises the score. Higher unemployment lowers it. Consumer price inflation (CPI) and producer price inflation (IPPI) lower it the further they are from the Bank of Canada's 2% target, in either direction. A higher overnight rate and a higher 10-year bond yield lower it, because borrowing costs more for small businesses. A wider yield spread raises it. Large yearly moves in the Canadian dollar, up or down, lower it. Each reading becomes a z-score, is converted to a 0 to 10 value with the normal distribution, and the eight values are averaged. The directions and equal weights are judgement calls.

## What the health score leaves out
M2++ money supply is left out because faster money growth is not clearly good or bad. Retail trade is left out because the Statistics Canada series used here ended in December 2022. The score covers national conditions only. It says nothing about a specific business, province or sector, and it is not a forecast.

## Yield spread and the overnight rate
The yield spread is the 10-year Government of Canada bond yield minus the Bank of Canada overnight rate. By definition, when the overnight rate rises and the 10-year yield does not move, the spread narrows by the same amount. A negative spread is called an inverted yield curve. It means short-term borrowing costs more than long-term borrowing, and it is often read as a sign that markets expect slower growth or rate cuts. When the overnight rate is cut faster than the 10-year yield falls, the spread widens again.

## Inflation measures
CPI is a price index where 2002 equals 100. Inflation means the yearly percent change in CPI, called CPI YoY. The Bank of Canada aims for 2%, the middle of a 1% to 3% range. IPPI is the Industrial Product Price Index, which tracks prices manufacturers receive. It can signal cost pressure before it reaches consumers.

## Why the indicators matter for small businesses
The overnight rate feeds into variable-rate loans and lines of credit. The 10-year yield influences longer fixed-rate borrowing. Unemployment affects both customer demand and how easy it is to hire. CPI and IPPI affect input costs and pricing. A weaker Canadian dollar raises the cost of imports and helps exporters.

## Forecasting models
EconSight forecasts CPI, the unemployment rate and the overnight rate 1 and 3 months ahead. VAR/VECM is an econometric model of how the three series move together. XGBoost is a machine learning model that uses lags, averages and yearly changes of all indicators to predict the change from today. Training for XGBoost skips March to June 2020 because the COVID shock was many times larger than any other move. Both models start from the last month with complete data.

## Forecast ranges and scenarios
P10 and P90 are the ends of a range around the XGBoost forecast. They come from a Monte Carlo simulation that resamples how far past forecasts missed, using only predictions made without seeing the outcome. Roughly 8 in 10 outcomes should fall inside the range if future errors look like past ones. The upside scenario means lower inflation, lower unemployment and a higher overnight rate; the downside scenario is the opposite.

## Forecast accuracy
Models were tested by replaying about four years of past forecasts, on data up to April 2026, and comparing the average miss with simple rules. The rules were "no change" and "last year's trend continues". The simple rules won four of six comparisons: CPI at 1 and 3 months, and unemployment and the overnight rate at 1 month. XGBoost had the smallest error for unemployment and the overnight rate at 3 months. Statistical significance has not been tested, so treat the forecasts as one input, not a certainty.

## Data sources and timing
Data comes from Statistics Canada and the Bank of Canada. Most series are monthly and appear one to two months after the month they describe. GDP is quarterly and is published about two months after the quarter ends, so the newest months have no GDP value yet. Models only use GDP once it would have been published.
