# LibreAlarm cloud collector

This Yandex Cloud Function runs on a one-minute timer, reads the LibreLinkUp graph once, and upserts its current and historical glucose readings into a Serverless YDB table. Its state is kept in YDB; the collector does not depend on the desktop app being open.

The frequency of available measurements depends on the sensor and LibreLinkUp synchronization. Polling once a minute checks for new data promptly; it does not make the sensor produce more frequent measurements. A five-minute overlap is re-upserted each run to repair brief gaps or corrected values. The YDB primary key makes these writes idempotent.

## Files

- `main.py` — Cloud Functions handler and collector logic.
- `requirements.txt` — runtime dependencies.
- `table.sql` — YDB schema.
- `test_main.py` — offline tests for timestamp conversion, deduplication, and incremental writes.

## Cloud resources

Create a **Serverless** YDB database and run `table.sql` in its query editor. Then create a service account for the collector and scope its access to the specific resources:

- `ydb.editor` on this YDB database, for reading the latest key and writing readings.
- `lockbox.payloadViewer` on the one Lockbox secret that holds the LibreLinkUp settings.
- `functions.functionInvoker` on the folder containing the Cloud Function, so the timer can invoke it.

Create a Lockbox secret with these key/value pairs:

- `LLU_EMAIL` — LibreLinkUp account email.
- `LLU_PASSWORD` — LibreLinkUp password.
- `LLU_PATIENT_ID` — optional when exactly one patient is connected; required when there is more than one.

Do not put the password, patient identifier, or real readings into this repository. Bind the secret keys to the Cloud Function version as environment variables. Set these non-secret function environment variables:

- `YDB_ENDPOINT` — the endpoint shown on the YDB database page, usually `grpcs://ydb.serverless.yandexcloud.net:2135` for Serverless YDB.
- `YDB_DATABASE` — the database path shown on that page.
- `LLU_REGION` — LibreLinkUp region code, default `EU2`.

Create a Cloud Function with the Python 3.12 runtime, entry point `main.handler`, 256 MB memory, and a 30-second execution timeout. Run `package.ps1` to build a ZIP containing the handler and dependency list, then upload that archive as the function code package. Attach the collector service account to the function and bind the Lockbox keys above. Do not make the function publicly invokable.

Create a Timer trigger for the function with cron expression:

```text
* * * * ? *
```

Yandex documents this expression as once per minute; timer cron uses UTC. Check the function logs after the first invocation. Successful runs log record counts and elapsed time. Failures log the exception type; a login-response schema mismatch also logs HTTP status, request field names and presence flags, response key names and types, and response validation field names/types, and an allowlisted category for any API error string. The API error text itself is never logged. No credential values, patient IDs, or glucose values are logged.

## Expected volume and cost

A 30-day month has about 43,200 scheduled calls, below Yandex Cloud Functions' monthly free allowance of 1,000,000 calls. The free execution allowance is 10 GB-hours, so runtime duration and memory still matter. Serverless YDB also has monthly free allowances for 1,000,000 request units and 1 GB of storage. These allowances are shared across the billing account, and any usage above them is billed. Verify actual usage in Yandex Cloud Billing after deployment.

The function retrieves about 12 hours of graph history from LibreLinkUp and backfills that history on its first successful run. If collection is interrupted longer than the API's available history window, some readings may no longer be recoverable from that endpoint.

## Desktop app

The Windows app remains the desktop interface and continues to keep its local SQLite history. This collector is an independent cloud service; connecting the desktop app to query or sync the YDB history is a follow-up step. Until then, the app's local history and the cloud archive are separate.
