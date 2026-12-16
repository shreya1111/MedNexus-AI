# Synthetic-data demo, not a clinical model

These scripts train a diabetes and a heart-disease classifier on **synthetic data**
that `train_*.py` generates from invented distributions (the CSV files are produced
by the scripts, they are not patient data). Any score they print, such as F1 or AUC,
describes how well a model separates two made-up distributions. It says nothing
about real clinical accuracy.

Nothing in the application loads these models. Do not present them to users as
medical risk predictions. To make them real you would need a vetted dataset,
clinical validation, and regulatory review.
