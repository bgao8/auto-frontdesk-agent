## data.py
- ### run()
    - **download()**
        - Downloads the NHTSA zips if missing, extracts them into data/nhtsa/raw/
    - **read_complaints()**
        - Groups file's rows into individual complaints
    - **build()**
        - Labels from systems_for in labels.py
        - Splits data into train, validate, test by recency
        - Two or more systems: dropped from train and val
    - **write()**
        - Writes build() dict into individual CSV files for train, val, test, and test_multi (data/nhtsa/processed/)
    - **summarize()**
        - Summarizes what build() did, including how many complaints the filter removed, number of datapoints per split, total staff/owner split


## labels.py
- Defines the classifier's 12 systems (SYSTEMS); they're the label set, not database names
- systems_for matches NHTSA component strings to our system names


## tfidf.py
- Why TF-IDF?
    - We are looking for specific correlating words, e.g. "transmission" -> powertrain, "windshield" -> visibility
    - We have 100k+ labeled samples
    - Cheap and fast, don't need a GPU, no calls, deterministic
- TF-IDF vectorization using sklearn.feature_extraction.text
- sklearn.pipeline Pipeline chains TF-IDF and logistic regression models
- 


## evaluate.py
- Holds metrics every model is scored with: accuracy, macro-F1, per-class precision and recall, confusion matrix
- Macro-F1 over accuracy because we don't want larger-scaled factors to dominate, and we want to keep weights across classes equal
-

## baselines.py
- ### run()
    - **_load_data()**
        - Loads train (2020–23) and val (2024); keeps only owner-written train complaints. Test is never touched here
    - **_keyword_baseline()**
        - Fits the keyword rules on train, scores them on val
    - **_fit_vectorizer()**
        - Fits TF-IDF on train text only (learns vocabulary + IDF), then turns train and val into TF-IDF matrices
        - Fit once and shared by every grid model, since it doesn't depend on C or class weight
    - **_fit_grid()**
        - Trains one logreg per grid cell: C ∈ {0.5, 2, 8} × class weight ∈ {none, balanced} = 6 models, 3 at a time
        - Calls _fit_lr for each cell
    - **_score_grid()**
        - Scores each model on val: all, owner-written, staff-written
    - **_select_best()**
        - Among the balanced models, picks the best owner-written val macro-F1
    - Saves the chosen model + fitted vectorizer as one Pipeline (models/triage/tfidf_lr.joblib)
    - **_best_model_report()**, **_save_results()**
        - Per-system scores, top confusions, top phrases per system; all numbers saved as JSON
- **_fit_lr(X, y, C, weight)** 
    - Trains one logreg model, for one setting of C and class weight, on text that's already been turned into TF-IDF vectors
    - X is the input TF-IDF vector as a 113k x 197k sparse matrix
    - y is their labels e.g. "brakes", "engine"
    - C is the inverse regularization strength 1/lambda
    - Weight is the class weight
- ### Inside .fit(X, y): where the learning actually happens
    - Our code only calls `.fit(X, y)` in _fit_lr; scikit-learn and SciPy do the training
    - **LogisticRegression.fit** (sklearn `linear_model/_logistic.py`)
        - Checks inputs and passes the settings on
    - **_logistic_regression_path** (same file)
        - Turns class_weight="balanced" into a weight per training complaint
        - Sets up the loss: softmax + cross-entropy over the 12 systems, plus an L2 penalty of strength 1 / (C × total sample weight)
    - **scipy.optimize.minimize(method="L-BFGS-B")**: the learning loop
        - Each step calls loss_gradient(W), which does:
            - scores = X · Wᵀ + b → each complaint's score for each system
            - probs = softmax(scores)
            - loss = class-weighted average of −log(prob of true system), + ½ × penalty strength × sum(W²) (intercepts aren't penalized)
            - gradient = how the loss changes as each weight changes
        - L-BFGS moves every weight in the direction that lowers the loss, using recent gradients to pick the step size
        - Stops when the gradient is ~0 (converged) or after max_iter (2000) steps
    - Result: the final W and b are stored on the model as coef_ and intercept_
    - Where our settings plug in: C → penalty strength, class_weight → per-complaint weights, max_iter → step limit

## threshold.py
- Run with `python -m frontdesk triage threshold`, after baselines (needs the saved model)
- Confidence cutoff τ for the triage tool: if the model's top probability ≥ τ, suggest a service; below τ, ask one follow-up question
- **TAU = 0.5** and **TARGET_ACCURACY = 0.90** are hard-coded decisions; the script measures them, it doesn't pick them
- ### run()
    - **_confidences()**
        - Loads the saved model and owner-written val; predict_proba gives 12 probabilities per complaint
        - Returns two arrays: each complaint's top probability, and whether that top guess was right
    - **_at_cutoff(top, correct, tau)**
        - Splits complaints at tau into confident (top ≥ tau) and unsure
        - coverage = share that's confident
        - accuracy if confident = acc(τ) = (# confident AND correct) / (# confident) = P(correct | top ≥ τ)
        - if calibrated = average top probability of the confident group, E[p | p ≥ τ]: what accuracy would be if the probabilities were honest
    - **_calibration()**, **_expected_calibration_error()**
        - Bins complaints by top probability; per bin, average confidence vs actual accuracy
        - ECE = the average gap, weighted by bin size (0 = perfectly calibrated)
    - **_plot_coverage_curve()**, **_plot_reliability()**
        - Saves the two figures to results/triage/figures/
    - Saves every number to results/triage/threshold_val.json and prints the report
- ### Why 0.5
    - It's not a formula; it's counted on val. τ is the floor of the confident group, so its accuracy is mostly set by the very confident complaints above it
    - 0.45 → 89.9% (misses 90%), 0.5 → 90.8% (meets it). Higher τ only means more follow-up questions
    - At 0.5: 82.6% get a suggestion right away, 17.4% get a follow-up; below 0.5 the guess is right only 55% of the time
- ### Calibration result
    - Underconfident: right more often than it claims (0.55 → actually 72% right). ECE 0.082
    - So 0.5 is a conservative cutoff
    - Recheck on the chat set (#28): short messages lower confidence

## keywords.py
- Keyword classification


vectorizer: pairs each word with the next one across the whole complaint (sentence breaks included; one-letter words are dropped first)
Across all 113k complaints, only keep the ones that appear in at least 5 complaints.