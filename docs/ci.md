# Continuous integration

The workflow runs pytest for pull requests against a disposable PostgreSQL database. The tests load the synthetic data themselves and need no external credentials.

`tests/test_regression.py` compares 34 API responses for the four planted stories with a saved fixture, evidence ids included. If a response is meant to change, rerun `python -m scripts.capture_regression` and explain the change in the pull request.
