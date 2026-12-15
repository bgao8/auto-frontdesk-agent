**Tfidf Vectorizer:**
- lowercase=True 
    - turn all strings lowercase for consistency
- ngram_range=(1, 2)
    - one and two-word terms, needs exact word matching
- min_df=5
    - a term must appear in at least 5 training complaints, otherwise dropped (counts complaints, not total mentions)
- max_features=200,000
    - max 200,000 terms; the vocabulary after min_df is 197,467, so the cap doesn't cut anything yet, but it's close (trigrams or more data would hit it)
- sublinear_tf=True
    - uses a log scale versus linear scale for weighting multiple instances of a term
- strip_accents="unicode"
    - removes accent marks for consistency

**Logistic Regression:**
- For each of the 12 systems, it learns one weight per TF-IDF column (term) plus an intercept

- A message's score for a system is the weighted sum of its TF-IDF values plus that intercept, and softmax turns the 12 scores into probabilities 

- Training adjusts the weights to minimize log loss (how surprised the model is by the true labels), plus a penalty on large weights


grid: a way to test the TF-IDF + logreg model on several combinations of hyperparameters, _select_best chooses the best option among the balanced models
- _fit_lr trains logreg for one cell in the grid
