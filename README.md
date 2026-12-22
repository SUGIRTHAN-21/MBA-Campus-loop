# CampusLoop

A college-based peer-to-peer rental, barter and free lending platform built with Flask and SQLite.

## Setup

1. Create and activate a virtual environment.
2. Install dependencies: `pip install -r requirements.txt`
3. Start the application: `python app.py`
4. Open `http://127.0.0.1:5000`

The database and tables are created automatically on first run.

## Clearing data

Running `python data.py` permanently deletes all students, items, requests, transactions and uploaded images.

## Payment

Payments are simulated. A fixed convenience fee of ₹2 is added to each rental. No real money is transferred and no payment credentials are stored.