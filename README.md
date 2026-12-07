This is a personal project that turns a synthetic UKG-style payroll register export into a local warehouse table, using no client data and making no claim of employment at UKG or any employer.

The input is a CSV I made up for this exercise. It is not a file from a live UKG tenant, and the column names are a plain register shape rather than a private UKG schema. Nothing here calls UKG, and nothing here is a client delivery.

## What it does

`load_register` reads the CSV, checks each row, and inserts earning lines into a local SQLite table. Loading the same file twice does not duplicate rows. A row missing a required field, or with a bad date or amount, is rejected and the database is left unchanged.

## Run the check

```bash
python3 -m unittest discover -s tests -v
```

Expected result: three tests, all OK.
