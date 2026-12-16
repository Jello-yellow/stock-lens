# Predicting Stock Prices: Problems, Leakage, and Backtest Mistakes

A short follow-up to the predictive algorithms study sheet. It covers what makes stock prediction special, and shows concrete examples of leakage and backtest errors that make bad models look good.

> **Note:** This is study material, not investment advice. A backtest is a test on the past, not a guarantee of future profit. Most short-term stock prediction fails after real costs.

---

## Contents

1. [Why Stock Prices Are Hard to Predict](#1-why-stock-prices-are-hard-to-predict)
2. [Problems That Hurt Stock Prediction](#2-problems-that-hurt-stock-prediction)
3. [Data Leakage: Concrete Examples](#3-data-leakage-concrete-examples)
4. [Backtest Mistakes: Concrete Examples](#4-backtest-mistakes-concrete-examples)
5. [Methods That Help](#5-methods-that-help)
6. [Checklist](#6-checklist)

---

## 1. Why Stock Prices Are Hard to Predict

- **Prices already use the news**: A stock price reflects what many buyers and sellers know. A public fact is usually in the price before you can trade on it. Your model must find something the market has not fully priced in yet.

- **Most moves are noise**: Daily returns are mostly random. A real edge is small. For example, a model with a 53% hit rate is normal for a weak edge, and a 51% hit rate is close to luck. Large, reliable edges are rare.

- **The target moves against you**: A stock can rise for a real reason and still fall because the whole market fell. Market moves often dominate single-stock signals, especially in a crisis.

- **Competition removes edges**: Many professional teams look for the same patterns. When a pattern becomes known, trading on it pushes the price until the edge shrinks or disappears.

- **Costs eat small edges**: A 53% hit rate with 1% average win and 1% average loss earns about 0.06% per trade before costs. A spread plus slippage often costs more than 0.06%. A real statistical edge can still lose money.

- **The past is not the future**: Company rules, interest rates, trading technology, and investor behavior change. A pattern from 2010 may not exist in 2026.

---

## 2. Problems That Hurt Stock Prediction

- **Low signal-to-noise ratio**: The useful pattern is tiny compared with random price swings. A model easily learns noise and reports it as signal.

- **Non-stationarity**: The average return, volatility, and relationships between stocks change over time. A model trained on calm years can fail in a volatile year. Fix: model returns, not prices; test across several periods; retrain over time.

- **Regime change**: A lasting shift, such as a rate shock, a new rule, or a market crash. A model can work for years in one regime and fail in the next.

- **Fat tails**: Large moves happen more often than a normal bell curve predicts. A strategy that looks safe in normal days can take a huge loss in a crash. A model should be tested on crash periods on purpose.

- **Autocorrelation and mean reversion**: Prices sometimes trend (momentum) and sometimes snap back (mean reversion). Both can appear at different times. A model that learns one can break when the market switches to the other.

- **Volatility is easier to predict than direction**: Big moves cluster with big moves. Predicting *how much* a stock will move is more reliable than predicting *which way*. Use volatility forecasts for position sizing (trade smaller when volatility is high).

- **Survivorship and delisting bias**: Testing only on today's index members ignores companies that failed or left. Those failures would have caused real losses.

- **Corporate actions**: Stock splits, dividends, and mergers change raw prices. A price drop from a split is not a crash. Always use adjusted prices and check the data source.

- **Publication lag**: Earnings, economic data, and analyst estimates become public later than the period they describe. Example: a company's Q4 results describe October to December but are released in February. Using them for a January prediction is leakage.

- **Short history and few independent bets**: A 10-year daily backtest has about 2,500 days, but many strategies make only a few hundred trades. A few lucky trades can dominate the result. The sample is smaller than it looks.

---

## 3. Data Leakage: Concrete Examples

Leakage means the model sees information it would not have had at prediction time. It produces amazing backtests and real losses.

- **Example 1: Using today's close to predict today's close**
  - **Mistake**: The label is "did the stock close up today?" and a feature is "today's high minus today's low." The high and low are only known at the close.
  - **Result**: The model learns that a big high–low range often means an up day. Accuracy looks high.
  - **Fix**: Build the feature from yesterday's data or earlier. Predict today's close from the previous close and earlier.

- **Example 2: Normalizing with the whole dataset**
  - **Mistake**: You scale every feature to have mean 0 and standard deviation 1 using the full 10-year dataset. Then you split into train and test.
  - **Result**: The test years' average and spread leak into the training data. The model looks slightly too good.
  - **Fix**: Fit the scaling on the training data only, then apply the same numbers to validation and test data.

- **Example 3: Using earnings before the release date**
  - **Mistake**: A feature is "reported EPS for the quarter." The model uses it for every day of the quarter, including weeks before the report.
  - **Result**: The model "knows" good earnings before the market does. Backtest profits look large.
  - **Fix**: Use point-in-time data. Attach each value to the date it became public, not the date of the period it covers.

- **Example 4: Using the current index list**
  - **Mistake**: You test "buy the stocks in today's S&P 500" from 2015 to 2025.
  - **Result**: Companies that were removed or failed are missing. The result is too good.
  - **Fix**: Use the index membership as it was on each test date (point-in-time membership).

- **Example 5: Filling missing prices with the future**
  - **Mistake**: A stock stops trading for a week. You fill the missing prices by interpolating between the price before and after the gap.
  - **Result**: The model sees future prices during the gap.
  - **Fix**: Forward-fill only past known values, or drop the gap. Never fill with a later value.

- **Example 6: Feature selection on all data**
  - **Mistake**: You compute the correlation of 200 indicators with next-day return using the full dataset, keep the best 10, and then split and train.
  - **Result**: The test data helped choose the features. The backtest is optimistic.
  - **Fix**: Choose features using the training data only, then test on data you have not looked at.

- **Example 7: Label leakage from a target price**
  - **Mistake**: The target is "did the price touch $150 this month?" and a feature is "analyst price target." If the analyst saw the month's trading before writing the target, the feature contains the outcome.
  - **Result**: Near-perfect accuracy in testing, useless live.
  - **Fix**: Check when each analyst target was published and use only targets published before the prediction moment. Ask of every feature: "Would I really know this value right now?"

- **Example 8: One stock, one split, wrong adjustment**
  - **Mistake**: Raw prices show a 50% drop on a split day. A model that uses "big overnight drop" as a buy signal learns from a fake crash.
  - **Result**: The signal is based on an accounting event, not real selling.
  - **Fix**: Use split- and dividend-adjusted prices and verify big jumps against the company's history.

---

## 4. Backtest Mistakes: Concrete Examples

A backtest replays a strategy on old data. Many backtests are wrong in ways that hide risk or create fake profit.

- **Example 1: The random split on time-series data**
  - **Mistake**: You shuffle 5 years of daily rows and split 80/20 randomly. A model uses 5-day returns as features.
  - **Result**: Monday's test row sits next to Tuesday's training row. The model sees almost the same data on both sides and scores high.
  - **Fix**: Split by time. Train on the oldest 70%, validate on the next 15%, test on the newest 15%. Never shuffle time-series rows.

- **Example 2: Ignoring trading costs**
  - **Mistake**: A strategy makes 2 trades a day with a 0.04% edge per trade and shows a 20% yearly gain before costs. Each trade pays a 0.05% spread plus slippage.
  - **Result**: Costs are about 0.1% per day of trades, which wipes out the edge. The real result is a loss.
  - **Fix**: Subtract realistic spread, commission, and slippage from every trade. Test with higher costs too.

- **Example 3: Buying at a price you could not get**
  - **Mistake**: A signal appears at the close. The backtest buys at that same day's close.
  - **Result**: You could not have placed that order after seeing the close. Live, you buy the next morning and often get a worse price.
  - **Fix**: When the signal is known after the close, trade at the next day's open. Use realistic fill prices.

- **Example 4: Trading halted or illiquid stocks**
  - **Mistake**: A strategy finds small stocks with a big move and assumes it can buy at the closing price.
  - **Result**: Small stocks may have wide spreads, thin volume, or a trading halt. The backtest fills orders the market would not fill.
  - **Fix**: Require enough liquidity. Cap order size as a share of daily volume. Skip days when trading is halted.

- **Example 5: Look-ahead in the universe**
  - **Mistake**: A 2026 model picks stocks using "market cap as of 2026" for a 2018 test.
  - **Result**: Today's winners are baked into the past. The strategy picks tomorrow's big companies before they were big.
  - **Fix**: Use the data values that existed on each test date.

- **Example 6: Too many tries, one reported winner**
  - **Mistake**: You test 200 parameter combinations and report the one with the highest backtest return.
  - **Result**: With 200 tries, some result will look great by pure chance. The reported winner is likely lucky.
  - **Fix**: Decide the rule before testing. Record every test. Keep a final test period untouched until the end. Check whether the result survives small changes in settings.

- **Example 7: One lucky period**
  - **Mistake**: A momentum rule made 40% from 2020 to 2021 and is assumed to work always.
  - **Result**: That period had unusual market conditions. The same rule may lose in a flat or falling market.
  - **Fix**: Test on at least one bull market, one bear market, and one sideways period. Report results per year, not only the total.

- **Example 8: Survivor-only data**
  - **Mistake**: A value strategy is tested on stocks still listed today.
  - **Result**: Bankrupt and delisted companies are missing, so losses were never counted.
  - **Fix**: Include all stocks that existed then, including those that later failed or left the index.

- **Example 9: Overlapping trades counted as many bets**
  - **Mistake**: The strategy holds each trade for 20 days and opens a new one every day. The backtest counts 5,000 trades as 5,000 independent tests.
  - **Result**: The trades overlap and share the same market moves. The number of independent bets is much smaller, so confidence is too high.
  - **Fix**: Count independent periods. Use walk-forward blocks or non-overlapping trades for the score.

- **Example 10: Overfitting to a chart pattern**
  - **Mistake**: A rule says "buy when the 50-day average crosses the 200-day average and the RSI is below 35." It was tuned until the backtest looked best.
  - **Result**: The exact numbers 50, 200, and 35 fit past noise. Nearby values give much worse results.
  - **Fix**: Check nearby settings. A real edge should not disappear when you change 50 to 48 or 60. Keep the rule simple.

- **Example 11: The model predicts up 99% of the time**
  - **Mistake**: The strategy holds long almost always. It rises in a backtest because the market rose over the period.
  - **Result**: The "model" is just market exposure. It is not prediction skill.
  - **Fix**: Compare with "buy and hold the index." Report the result after market moves are removed, or test in down markets too.

- **Example 12: Continuous retraining on test data**
  - **Mistake**: You retrain the model every month using all data up to today, then report the newest month as the test result.
  - **Result**: Each test month was chosen after seeing the last results. Small tweaks slowly fit the test set.
  - **Fix**: Fix the recipe first. Use walk-forward testing where each test block is scored once and never revisited for tuning.

---

## 5. Methods That Help

- **Point-in-time data**: Store each value with the date it became public. Build every feature from values known at the prediction moment. This one habit prevents most leakage.

- **Time-based splits and walk-forward testing**: Train on older data, test on the next block, roll forward, repeat. Average the scores across blocks. Report the worst block as well as the average.

- **A simple baseline**: Always compare with "no change" (random walk), "always predict up," and "buy and hold the index." If the model cannot beat these after costs, stop.

- **Predict returns, not prices**: Prices drift up, so "prices rise" is a trivial pattern. Returns are closer to stable and comparable across stocks and periods.

- **Cost and slippage model**: Subtract spread, commission, and slippage on every trade. Test with costs higher than you expect. Trade at the next open when the signal comes after the close.

- **Liquidity limits**: Cap the trade size as a share of average daily volume. Exclude halted and very thin stocks.

- **Full universe data**: Include failed, delisted, and removed stocks. Use index membership as it was on each date.

- **Guard against too many tries**: Write the idea down before testing. Count all tests. Keep a final test set locked. Ask: "How many ideas did I try before this one?"

- **Stability checks**: Change a setting slightly. Check different years. Check different stocks. A real edge is rough and stable. A fake edge breaks with a small change.

- **Cross-check with fewer, independent bets**: Use non-overlapping test blocks, or count the number of independent market periods. Do not treat overlapping trades as independent proof.

- **Use probabilities for risk, not just signals**: A model that says "60% chance of up" is more useful when combined with position sizing. Risk limits and stop rules protect you when the model is wrong.

- **Paper trading**: Run the model live with no money for a few months. It catches timing bugs, data errors, and cost mistakes before real losses. It does not prove the edge is real.

- **Monitor and retire**: Track live errors, hit rate, and drawdown. Retrain on a schedule. Stop the model if its results fall outside what the backtest prepared you for.

---

## 6. Checklist

- [ ] Could I know every feature's value at the exact prediction moment (point-in-time check)?
- [ ] Did I use only past data to clean, scale, and choose features?
- [ ] Did I split by time and use walk-forward testing?
- [ ] Did I compare against "no change" and "buy and hold the index" after costs?
- [ ] Did I subtract realistic spreads, commissions, and slippage?
- [ ] Did I trade at a realistic time and price (for example, the next open)?
- [ ] Did I include failed and delisted stocks, and past index membership?
- [ ] Did I test across a bull market, a bear market, and a flat period?
- [ ] Did I check that the result is stable when settings change slightly?
- [ ] Did I count every test I ran, not only the winners?
- [ ] Did I avoid counting overlapping trades as independent proof?
- [ ] Did I look at the final test set only once?
- [ ] Did I plan for monitoring, retraining, and stopping the model?

- **Rule of thumb**: A backtest with near-perfect accuracy, a smooth rising equity curve, or a large profit with few trades is a warning sign. Assume a bug or leakage until you prove otherwise. Small, rough, stable edges found across many periods are more believable.

---

*End of study sheet.*
