# Predictive Algorithms: Study Sheet

A plain-English guide to how predictive algorithms work, how to build one step by step, how to measure it, and what makes prediction hard, especially with market data.

> **Note:** This is study material, not investment advice. A predictive model gives a probability or an estimate, not a promise. Past patterns do not guarantee future results. Test any idea on paper before you risk money.

---

## Contents

1. [What a Predictive Algorithm Is](#1-what-a-predictive-algorithm-is)
2. [The Parts of a Prediction Problem](#2-the-parts-of-a-prediction-problem)
3. [Types of Prediction Tasks](#3-types-of-prediction-tasks)
4. [The Building Process](#4-the-building-process)
5. [Data: The Fuel of Prediction](#5-data-the-fuel-of-prediction)
6. [Common Algorithms in Plain English](#6-common-algorithms-in-plain-english)
7. [Measuring How Good a Model Is](#7-measuring-how-good-a-model-is)
8. [Overfitting and Generalization](#8-overfitting-and-generalization)
9. [Predicting Markets and Time Series](#9-predicting-markets-and-time-series)
10. [Tools and a Small Worked Example](#10-tools-and-a-small-worked-example)
11. [Common Mistakes Checklist](#11-common-mistakes-checklist)
12. [Formulas Explained](#12-formulas-explained)

---

## 1. What a Predictive Algorithm Is

- **Prediction**: A statement about something not yet known or not yet measured. It can be a number (tomorrow's temperature), a category (will this email be spam or not), or a probability (a 70% chance of rain). Good prediction comes from finding patterns in data that repeat.

- **Predictive algorithm**: A set of steps, usually a math formula tuned by data, that turns inputs into a prediction. You "train" it by showing it many past examples, and then it makes predictions on new examples. The process of letting a computer learn the formula from data is called **machine learning**.

- **Model**: The trained algorithm, including its chosen numbers (called parameters or weights), saved as a file you can use again. "Model" and "predictive algorithm" are often used to mean the same thing.

- **Why predictions can work**: Many things follow patterns. Ice cream sales rise in summer. Fraudulent card purchases look different from normal ones. Emails with "free money" are often spam. A model learns these patterns from the past.

- **Why predictions fail**: The future may not look like the past. Patterns can be coincidence. Important information may be missing. In markets, many smart people compete to find the same patterns, which reduces the edge. This is why testing on unseen data is the core of the whole field.

- **Correlation is not causation**: Two things moving together does not mean one causes the other. A model that learns "umbrella sales predict rain" is useful, but "umbrella sales cause rain" is wrong. If the real cause changes, a model built on the wrong cause breaks.

- **Prediction vs explanation**: Some models are built just to predict well (accuracy matters most). Others are built to explain why (you need to understand the effect of each input). Complex models often predict better and explain worse. Choose based on your goal.

---

## 2. The Parts of a Prediction Problem

- **Target (label, outcome, y)**: The thing you want to predict. Examples: tomorrow's return, whether a customer will leave, the price of a house. A clear target is the first step. Vague targets give vague models.

- **Features (inputs, predictors, X)**: The information you give the model to make the prediction. Examples: past prices, trading volume, company earnings, customer age, day of the week. Good features carry real signal about the target.

- **Feature engineering**: Creating new inputs from raw data. Examples: turning a date into day-of-week and month, computing a 20-day moving average, or measuring how far today's price is from its recent high. Good features often matter more than the choice of algorithm.

- **Training set**: The older examples the model learns from. The model sees both the features and the correct answers here.

- **Validation set**: A separate set of examples used to compare models and tune settings. The model does not learn from it, but you use it to make choices.

- **Test set**: A final set of examples that is kept locked away until the very end. It gives an honest estimate of how the model will do on new data. If you look at it too often and adjust your model, it slowly leaks into your decisions and stops being a fair test.

- **Baseline**: A simple prediction to beat. Examples: "predict tomorrow is the same as today," "always predict the average," "always guess the most common class." A fancy model that does not beat a simple baseline is not useful.

- **Parameters**: The numbers the model learns during training, such as the slope in a line or the weights in a neural network.

- **Hyperparameters**: The settings you choose before training, such as how complex a tree may be or how fast a model learns. You choose them by trying values and checking the validation set.

- **Loss function**: A math rule that scores how wrong a prediction is. Training means adjusting the parameters to make the loss as small as possible. Mean squared error is a common loss for number prediction; log loss is common for probability prediction.

---

## 3. Types of Prediction Tasks

- **Regression**: Predicting a number on a continuous scale. Examples: house price, tomorrow's temperature, expected sales. Measured with errors like MAE and RMSE.

- **Classification**: Predicting a category. Examples: spam or not spam, up or down, will default or will not default. If there are only two classes, it is called **binary classification**.

- **Probability prediction**: Predicting how likely something is, such as a 0.65 chance the stock closes higher. This is often more useful than a hard yes or no, because you can act differently on strong and weak signals. Convert the probability to a class with a threshold, such as "predict up if probability is above 0.55."

- **Time-series forecasting**: Predicting future values of a sequence using its own past. Examples: daily sales, electricity demand, stock prices. Order matters here: you may only use information that existed at the time of the prediction.

- **Supervised learning**: Learning from examples where the correct answer is known (labeled data). Regression and classification are both supervised. Most practical predictive algorithms start here.

- **Unsupervised learning**: Finding structure in data with no correct answers given. Examples: grouping similar customers (clustering), or reducing many features to a few (dimensionality reduction). It is used to explore and to build features, not to predict a known target directly.

- **Reinforcement learning**: A system learns by taking actions and receiving rewards or penalties. It is used for control problems, such as a robot moving or a game player, and less often for simple prediction.

- **Ranking**: Putting items in order of likelihood. Examples: which search results to show first, or which 20 stocks look most likely to rise today. Measured with ranking metrics rather than simple accuracy.

- **Anomaly detection**: Finding rare events that look unusual, such as fraud or a broken sensor. The hard part is that there are few examples of the rare event.

---

## 4. The Building Process

1. **Define the question in one sentence.** "Will this stock close higher tomorrow than today?" State the target, the time horizon, and what decision the prediction will support. A clear question tells you which metric matters.

2. **Get and inspect the data.** Collect enough history to cover different conditions (good times and bad for markets). Look at it: check ranges, missing values, duplicates, and odd spikes. Plot a few series over time. Many mistakes are visible before any modeling.

3. **Clean the data.** Fix or remove bad rows, handle missing values, and align dates and units. Decide each cleaning rule from the data itself, not from the labels you are trying to predict.

4. **Split the data correctly.** Use the oldest data for training and the newest for testing when the order matters (as with time series). Never let future data enter training. A random split is fine only when rows are truly independent, such as photos of different houses.

5. **Build a simple baseline.** For example, predict the average, or predict "no change" from the previous day. Write down its score. This is the number every later model must beat.

6. **Make a few features.** Start with a small set that you can justify with common sense. More features are not always better: noisy features add confusion and invite overfitting.

7. **Train a simple model first.** Linear regression, logistic regression, or a small decision tree. Simple models are fast, hard to break, and easy to understand. They often get most of the way there.

8. **Evaluate on the validation set.** Compare against the baseline with the right metric. Guess whether the result is real signal or luck: is the sample size large, is the gap big, does it hold in different periods?

9. **Improve step by step.** Add features, try a stronger model, tune hyperparameters. Change one thing at a time so you know what helped. Stop when gains are small or come with too much complexity.

10. **Test once on the final test set.** Use this number in your report. Do not keep tweaking the model after seeing the test score; that is how test results become optimistic.

11. **Use it and watch it.** When the model runs on live data, monitor its inputs and its errors. Data drifts, markets change, and a model that was good last year can quietly decay. Plan for retraining and for stopping the model if it fails.

- **Small data hack: the validation loop.** If your data is small, use **cross-validation**: split the training data into several parts (folds), train on all but one, test on the held-out fold, and repeat until every fold has been tested. Average the scores. For time series, always roll forward in time: train on older data, test on the next block, then move the window forward (called **walk-forward validation**).

- **The golden rule**: Any decision you make by looking at data (cleaning rules, feature choice, model choice, hyperparameters) should be based on the training and validation data. The test set answers one question at the end: how good is this final recipe on unseen data?

---

## 5. Data: The Fuel of Prediction

- **Signal**: The real, repeatable pattern in the data that helps predict the target. Example: stocks with strong recent momentum have, historically, tended to keep rising for a while more often than chance.

- **Noise**: Random, meaningless variation that is not repeatable. Nearly all real data mixes signal and noise. A model that chases noise looks great in training and fails in real life.

- **Data leakage**: When information from the future or from the answer sneaks into the features. Examples: using tomorrow's price to predict tomorrow's price, using a value that was revised later, or letting the model see the test set. Leakage is the most common reason a model looks brilliant in testing and loses money in real life. Check every feature: "Would I really have known this value at the time of the prediction?"

- **Look-ahead bias**: A specific kind of leakage in time-series work: using data that was published or known only after the moment of the prediction. Example: using the day's closing price to "predict" the day's close earlier that morning.

- **Survivorship bias**: When your data only includes things that survived to today. Example: testing a stock strategy on today's S&P 500 companies ignores companies that failed and left the index. This makes past returns look better than they were.

- **Sampling bias**: When your data does not represent the real world. Example: a survey of app users misses people who do not use apps. A model trained on biased data makes biased predictions.

- **Class imbalance**: When one answer is much more common than another, such as fraud (rare) versus normal (common). A model can get 99% accuracy by always saying "normal" and still be useless, because it never catches fraud. Fix this with better metrics (precision, recall), different thresholds, or by resampling the data.

- **Missing data**: Empty values in the data. You can drop rows (safe only if few and random), fill with a sensible value such as the median (called **imputation**), or use a model that handles missing values. Decide the fill rule using only past or training data so you do not leak the future.

- **Outliers**: Values far from the rest, such as a price jump from a stock split or a typo. Some are errors (fix or remove them); some are real events (keep them, because they matter). Always check the cause before removing.

- **Stationarity**: A time series is stationary when its statistical behavior (average, spread, and how it relates to its own past) stays stable over time. Many models assume stationarity. Stock prices are usually not stationary (their average level drifts), but returns or percentage changes are closer to stationary. Transforming prices into returns or changes is a common fix.

- **Data snooping (p-hacking)**: Trying many ideas until one looks good by luck, then reporting only that one. If you test 100 random strategies, a few will look great by chance. Guard against it with a clear hypothesis before testing, fewer tests, and a final test on untouched data.

- **Regime change**: A lasting shift in how the world behaves, such as a change in interest rates, rules, or technology. A model trained only in one regime can fail badly when the regime changes. Include several different periods in your data and keep the model simple.

---

## 6. Common Algorithms in Plain English

- **Linear regression**: Fits a straight line (or flat plane with many inputs) through the data: prediction = a constant plus each feature times its weight. Easy to explain and fast. It captures only straight-line relationships, so it underfits curved patterns. Good first model for number prediction.

- **Logistic regression**: Like linear regression, but turns the output into a probability between 0 and 1 using an S-shaped curve, then classifies at a threshold. Good first model for yes/no prediction. Despite the name, it is used for classification.

- **Decision tree**: A flowchart of yes/no questions, such as "Is momentum positive? Then is volume high? Then predict up." Easy to read and handles curved patterns and mixed data. A single tree overfits easily by memorizing the training data, so it is often kept small.

- **Random forest**: Many decision trees, each trained on a random sample of rows and features, then votes are averaged. The averaging cancels much of each tree's overfitting. Strong, reliable, and works well with little tuning. Harder to explain and slower to predict than one tree.

- **Gradient boosting (for example XGBoost and LightGBM)**: Builds trees one after another, each new tree fixing the mistakes of the trees before it. Often the best-performing method for tabular data (spreadsheet-like rows and columns), such as credit scoring or demand prediction. Needs careful tuning to avoid overfitting and can be sensitive to data leakage.

- **k-nearest neighbors (k-NN)**: Predicts by finding the k most similar past examples and copying their answer (a majority vote or average). Simple and intuitive. Slow on large data, sensitive to feature scaling, and weak when there are many features.

- **Support vector machine (SVM)**: Finds the boundary that best separates classes, with a wide gap (margin) between them. Works well on small and medium datasets and can handle curved boundaries with a trick called a kernel. Less common on very large data now.

- **Naive Bayes**: Uses simple probability math and assumes features are independent of each other. Very fast and decent for text tasks such as spam filtering. The independence assumption is usually wrong, but the method still works surprisingly well.

- **Neural network (deep learning)**: Layers of simple connected units that learn complex patterns, such as images, sound, and language. Needs a lot of data and computing power. Hard to interpret and easy to overfit on small data. For ordinary table data, boosted trees usually match or beat it.

- **ARIMA and exponential smoothing**: Classic time-series models that predict a series from its own past values and past errors. ARIMA handles trends and short-term patterns after the series is made stationary; exponential smoothing gives more weight to recent observations. Good for stable series such as demand or temperature; they do not use outside features unless extended (for example ARIMAX).

- **Long short-term memory (LSTM) and transformers**: Neural networks designed for sequences. They can learn long-range patterns in text, speech, and series. Data-hungry and easy to overfit on noisy financial data. Transformers are the basis of modern language models.

- **Ensemble**: Combining several models into one prediction, usually by averaging or voting. Different models make different mistakes, so the group is often better than any member. Random forest and gradient boosting are both ensembles.

- **The no-free-lunch idea**: No single algorithm is best for every problem. The best choice depends on the data size, the pattern shape, the need for explanation, and how much tuning you can do. Always compare a few options against the baseline on your own validation data.

---

## 7. Measuring How Good a Model Is

- **Accuracy**: The share of predictions that are correct. Easy to understand, but misleading when one class is much more common. Always pair it with a baseline.

- **Confusion matrix**: A table of the four outcomes for yes/no prediction: true positive (said yes, was yes), true negative (said no, was no), false positive (said yes, was no), and false negative (said no, was yes). Most classification metrics come from this table.

- **Precision**: Of all the times the model said "yes," the share that were really yes. High precision means few false alarms. Important when acting on a "yes" is costly, such as a trading signal.

- **Recall (sensitivity)**: Of all the real "yes" cases, the share the model caught. High recall means few missed cases. Important when missing a "yes" is costly, such as fraud or disease.

- **Precision–recall tradeoff**: You can usually get more recall by accepting lower precision, and the reverse. Adjusting the probability threshold moves the model along this tradeoff. Choose the balance that fits the cost of each mistake.

- **F1 score**: The harmonic mean of precision and recall, a single number that balances the two. Useful when classes are imbalanced and you need one score.

- **True/false positive rate and ROC curve**: A plot of recall (true positive rate) against the false positive rate as the threshold changes. It shows how well the model separates the two classes across all thresholds.

- **AUC (area under the ROC curve)**: A single score from 0.5 (random guessing) to 1.0 (perfect separation). It says how often the model ranks a random positive case above a random negative case. Useful for comparing models on the same data. It hides the actual threshold you will use, so also check precision and recall at your threshold.

- **MAE (mean absolute error)**: The average size of the prediction error, in the units of the target. Example: an MAE of $5,000 on house prices means predictions miss by $5,000 on average. Easy to explain, less sensitive to big misses.

- **RMSE (root mean squared error)**: Similar to MAE, but it squares errors first, so big misses count much more. Use it when large errors are especially bad. Always compare it with the baseline's RMSE.

- **MAPE (mean absolute percentage error)**: The average error as a percentage of the true value. Easy to read, but breaks when true values are zero or near zero.

- **R-squared (R²)**: The share of the target's variation explained by the model. 1.0 means perfect, 0 means no better than always predicting the average, and negative values mean worse than the average. It does not show whether the model is useful for decisions.

- **Hit rate**: The share of times the predicted direction was correct, common for market signals. A 55% hit rate can still lose money after costs if losses are bigger than gains, so pair it with profit and loss analysis.

- **Sharpe ratio (for return forecasts)**: Average return divided by the variability of returns, often annualized. It measures return per unit of risk. A strategy can look good in a backtest and fail live because of costs, slippage, and overfitting.

- **Backtest and walk-forward test**: A backtest applies a strategy to historical data as if trading in the past. Walk-forward testing repeats it on moving time windows: train on old data, test on the next block, roll forward. It is the honest way to test time-series models. Include trading costs, taxes, and slippage, or the results are fiction.

- **Log loss**: A score for probability predictions that punishes confident wrong guesses hard. Lower is better.

- **Cost-sensitive evaluation**: Judge the model by the real cost of its mistakes, not just a generic score. Examples: a false trading signal costs fees and losses; a missed fraud costs the transaction amount. Pick the metric that tracks the money or the goal.

- **Baseline comparison**: Every score means little alone. Report "model vs baseline" side by side: for example, "hit rate 52% vs 50% for always predicting up," or "MAE $4,800 vs $6,200 for predicting the average."

---

## 8. Overfitting and Generalization

- **Overfitting**: When a model memorizes the training data, including its noise, and fails on new data. Signs: near-perfect training scores, much worse validation or test scores. It is the most common failure in predictive work.

- **Underfitting**: When a model is too simple to capture the real pattern. Signs: poor scores on both training and validation data. Fix it with better features or a more flexible model.

- **Generalization**: How well a model performs on new, unseen data. This is the only thing that matters in practice. Every design choice should aim at generalization, not at a high training score.

- **Bias–variance tradeoff**: Bias is error from a model that is too simple (it misses patterns). Variance is error from a model that is too sensitive to the training sample (it sees patterns that are not there). Making a model more complex lowers bias and raises variance. The sweet spot balances the two.

- **Regularization**: Adding a penalty for complexity to keep a model from overfitting. Examples: keeping a tree shallow, limiting the number of features, adding an L1 or L2 penalty to regression weights (L1 can push weights to zero, which also selects features), or stopping training early. It trades a little training accuracy for better new-data accuracy.

- **Cross-validation**: Testing a model on several different splits of the training data to get a more stable estimate and to catch overfitting early. Remember the time-series rule: older data trains, newer data tests, and the window always moves forward.

- **Data augmentation**: Creating more training examples by slightly changing existing ones, such as flipping or cropping images. It reduces overfitting in image and text work, but use it carefully with time series.

- **More data**: The most reliable cure for overfitting is more good data, especially data from different periods and conditions. But more of the same biased or leaky data does not help.

- **Feature selection**: Keeping only the features that carry real signal. Too many noisy features invite overfitting. Select features using training data only, and check whether the model still works without each one.

- **Early stopping**: Watching validation error during training and stopping when it starts to rise instead of falling further. Simple and effective for boosted trees and neural networks.

- **Dropout**: Randomly ignoring some units during neural network training so the network cannot lean too hard on any one path. A regularization trick for neural networks.

- **Hyperparameter tuning**: Searching settings (such as tree depth or learning rate) by checking validation scores. Do it inside cross-validation so the final test set stays untouched. Do not tune forever: gains that are tiny compared with noise are probably luck.

---

## 9. Predicting Markets and Time Series

- **Why markets are hard**: Prices already reflect much public information. Many well-funded teams search for the same edges. Competition removes easy profits fast. Random news moves prices. For these reasons, most attempts to predict short-term stock prices fail, especially after costs. Treat any apparent edge with deep suspicion.

- **The efficient market idea**: The weak form says current prices already reflect past prices, so technical patterns alone should not reliably beat the market. Markets are not perfectly efficient, but they are close enough that beating them consistently is rare. Use this as your default assumption, and demand strong evidence to think otherwise.

- **Random walk**: The idea that tomorrow's price equals today's price plus a random change with no predictable pattern. Under this idea, the best forecast is "no change," which makes it a strong baseline for price prediction.

- **Returns, not prices**: Model the percentage change or log change in price, not the raw price. Prices drift upward over time, so a model that just learns "prices go up" will look good on prices while learning nothing. Returns are closer to stationary and comparable across stocks.

- **Autocorrelation**: How much a series relates to its own past values at different lags. Positive autocorrelation means a rise tends to be followed by a rise (momentum-like); negative means a rise tends to be followed by a fall (mean reversion). A model can use lagged values (yesterday's return, the return three days ago) as features.

- **Mean reversion**: The tendency of prices or values to move back toward an average after moving far away. Opposite of momentum. Both effects appear in markets at different times and scales, which makes exploiting them unreliable.

- **Volatility clustering**: Big price moves tend to be followed by big moves, and calm periods by calm periods. Volatility is much easier to predict than direction. A common practical use of prediction is risk sizing: when predicted volatility is high, trade smaller.

- **Look-ahead bias in practice**: Examples: using the day's closing price to predict the day's close, using financial data before its publish date, using an index's current members, or normalizing features with the full dataset average (which includes the future). Build every feature as if you were standing at the prediction time with only known information.

- **Survivorship and delisting bias**: Test on a list of stocks that includes companies that went bankrupt or were delisted, not just today's survivors. Excluding failures makes returns look better than they were.

- **Transaction costs and slippage**: Every trade pays spreads, commissions, taxes, and gets worse prices when large. A signal that looks profitable before costs often loses money after them. Subtract realistic costs from every backtest. Spreads and slippage are defined in the stock market study sheet.

- **Multiple testing**: If you test hundreds of indicators on one dataset, some will look profitable by pure chance. Decide the hypothesis first, keep the number of tests small, record all of them (not only the winners), and demand out-of-sample confirmation.

- **Regime dependence**: A strategy may work in a rising, low-rate market and fail in a crash or a high-rate period. Test across several periods (for example a bull market, a crash, and a sideways market). If the edge appears only in one period, it is likely luck or a regime-specific effect.

- **P-hacking and data mining**: The same problem as data snooping: torturing the data until it confesses. Guard rails are a hypothesis written before the test, a held-out final test set, and a skeptical review of how many ideas were tried.

- **Crowding and decay**: When many traders use the same signal, its edge shrinks or disappears. A pattern that worked years ago may be arbitraged away. This is why live monitoring and periodic retraining matter.

- **Paper trading**: Running the model on live data with no real money for a period to see if it behaves as expected. It is not a perfect test, but it catches data errors, cost assumptions, and timing bugs before real losses.

- **Risk management matters more than the forecast**: Even a small real edge can be ruined by one oversized bet. Position sizing, stop limits, diversification, and a limit on how much you can lose are what keep you in the game. A model's probability output should feed risk decisions, not replace them.

---

## 10. Tools and a Small Worked Example

- **Python**: The most common language for building predictive models. Key libraries: **pandas** for tables and time series, **NumPy** for math, **scikit-learn** for classic models and metrics, **XGBoost** or **LightGBM** for boosted trees, and **statsmodels** for time-series models and tests.

- **Spreadsheets**: Good for exploring a small dataset, quick baselines, and simple regression. Not suited for large data or repeatable pipelines.

- **R**: Strong for statistics and time series. **SQL** is where most real-world data work starts, because data lives in databases.

- **Jupyter notebooks**: Interactive documents that combine code, charts, and notes. Good for study and exploration. Production systems usually move the final code into plain script files.

- **Worked example (predicting house prices)**:
  - **Question**: Predict the sale price of a house.
  - **Data**: 1,000 recent sales with features: size in square meters, number of bedrooms, age, distance to the city center, and neighborhood average price. Target: sale price.
  - **Split**: 700 rows for training, 150 for validation, 150 for test (random, because sales are independent).
  - **Baseline**: Always predict the training average price, say $300,000. On validation, its MAE is $60,000.
  - **First model**: Linear regression on the five features. On validation, its MAE is $42,000. It beats the baseline by $18,000, so the features carry real signal.
  - **Improve**: Add a feature "price per square meter in the same area last month" and try a gradient boosting model. Validation MAE drops to $38,000.
  - **Test**: Check once on the test set: MAE $39,500. Close to validation, so the model seems stable and not badly overfit.
  - **Use**: For a new house, the model gives a predicted price with a typical error of about $40,000. Report the range, not just one number.

- **Worked example (predicting stock direction)**:
  - **Question**: Will stock ABC close higher tomorrow than today? Target: 1 for up, 0 for down.
  - **Features**: Returns over the last 1, 5, and 20 days, volume compared with its 20-day average, and the market index's return over the last 5 days. All computed from data known at today's close.
  - **Split**: Train on 2015–2021, validate on 2022–2023, test on 2024–2025. Never shuffle.
  - **Baseline**: Always predict "up" if the stock rose more often in training (say 53% of days). Validation hit rate: 52%.
  - **Model**: Logistic regression. Validation hit rate: 53.5%, AUC 0.52. That is a tiny edge and could be luck. Check different years; if the edge appears in only one year, do not trust it.
  - **Costs**: A 53% hit rate with average win of 1% and average loss of 1% earns about 0.06% per trade before costs. Spreads and slippage often cost more than that, so the strategy may lose money after costs.
  - **Lesson**: A model can be statistically real and still not make money. Always compare against costs, the baseline, and the random-walk forecast.

---

## 11. Common Mistakes Checklist

- [ ] Is the target defined clearly, including the time horizon?
- [ ] Did I check every feature for data leakage: would I have known this value at prediction time?
- [ ] Did I split by time (old to new) when the order matters?
- [ ] Did I build a simple baseline and report the model next to it?
- [ ] Are classes imbalanced, and did I use precision, recall, and F1 instead of accuracy alone?
- [ ] Did I look at the test set only once, after all choices were made?
- [ ] Did I test the model in different time periods or conditions?
- [ ] Did I include realistic transaction costs, taxes, and slippage in any market test?
- [ ] Is my sample large enough, and is the edge bigger than random noise?
- [ ] Did I try many ideas by luck, and would the result survive a correction for that?
- [ ] Can I explain in plain words why the model should keep working in the future?
- [ ] Do I have a plan to monitor errors and retrain, and a limit on losses if the model fails?

- **Rule of thumb**: A result that looks too good (near-perfect accuracy, large profits in a backtest) is usually a bug or leakage until proven otherwise. Simple models that beat a baseline by a small amount across many periods are more believable than complex models with spectacular scores.

- **The most useful question**: "What would I have known at the moment of prediction?" Asking this at every step catches most fatal mistakes early.

---

## 12. Formulas Explained

- **Linear regression: prediction = b0 + b1×x1 + b2×x2 + ...**. Each input x is multiplied by a weight b, and the results are added to a starting value b0. Training finds the weights that minimize squared error on the training data. Example: price = $50,000 + $2,000 × size in square meters. With one input, this is a straight line; with more, a flat plane.

- **Logistic regression: p = 1 ÷ (1 + e^(−(b0 + b1×x1 + ...)))**. The inner part is the same weighted sum as linear regression. The outer S-curve maps any number to a probability between 0 and 1. Predict "yes" when p is above your threshold, often 0.5 but not always. Example: p = 0.72 means a 72% chance of the event.

- **Mean squared error (MSE) = average of (actual − predicted)²**. It squares each error so positive and negative misses do not cancel, then averages. Squaring punishes large misses more. RMSE is the square root of MSE, which brings it back to the target's units.

- **MAE = average of |actual − predicted|**. The average size of the miss, ignoring direction. Example: actual $310,000, predicted $280,000 gives |−$30,000| = $30,000.

- **MAPE = average of |actual − predicted| ÷ |actual| × 100%**. The average percentage miss. Example: $30,000 ÷ $310,000 × 100% ≈ 9.7%.

- **R² = 1 − (sum of squared model errors ÷ sum of squared errors from the average)**. The share of variation the model explains. Example: if model error is 40% of the error from predicting the average, R² = 0.60. A negative R² means worse than the average.

- **Accuracy = correct predictions ÷ total predictions**. Example: 90 correct out of 100 = 90%. Not enough alone when classes are imbalanced.

- **Precision = true positives ÷ (true positives + false positives)**. Example: 40 correct "up" calls out of 50 "up" calls = 80% precision.

- **Recall = true positives ÷ (true positives + false negatives)**. Example: 40 caught "up" days out of 60 real "up" days = 67% recall.

- **F1 = 2 × (precision × recall) ÷ (precision + recall)**. Example: precision 0.80, recall 0.67 gives F1 = 2 × 0.536 ÷ 1.47 ≈ 0.73. It is high only when both precision and recall are high.

- **Return over a period = (ending price − starting price + dividends) ÷ starting price**. Example: ($110 − $100 + $3) ÷ $100 = 13%. Models often predict this percentage change rather than the raw price.

- **Log return = ln(ending price ÷ starting price)**. A mathematically convenient version of return that adds up nicely over time and behaves more evenly. Example: ln(110 ÷ 100) ≈ 0.095, about 9.5%. The stock market study sheet lists return, CAGR, and basis point formulas in more detail.

- **Annualized Sharpe ratio = (average return − risk-free rate) ÷ standard deviation of returns × √(periods per year)**. The return earned for each unit of swing. Higher is usually better, but a high Sharpe on a short backtest may be luck. Common periods per year are 252 for daily trading days and 12 for monthly data.

- **Walk-forward window**: train on days 1 to N, test on days N+1 to N+M; then train on days 1+M to N+M, test on the next M days; repeat. Every test block uses only data from before it. Average the test scores across all blocks.

---

*End of study sheet.*
