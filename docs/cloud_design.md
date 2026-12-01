# Moving to GCP

The stack is already containers plus Postgres, so moving changes where things run, not how
they work. Region: `africa-south1` (Johannesburg). That is a cross-border transfer under
the Data Protection Act, so a DPIA comes first.

| Need | Service | Why |
| --- | --- | --- |
| Landing files | **Cloud Storage**, raw files deleted after 13 months | Replaces the shared folder; cheap, versioned. |
| Warehouse | **Cloud SQL for PostgreSQL** (1 vCPU, 3.75 GB, backups with point-in-time recovery) | Same engine: SQL, marts and migrations move unchanged. |
| Orchestration | **Cloud Run Jobs** triggered weekly by **Cloud Scheduler**, with retries | The DAG's tasks are already CLI commands in our image. |
| Dashboard | **Cloud Run** behind **Identity-Aware Proxy** | Google Workspace sign-in, passed to the app's `header` SSO mode. |
| Secrets | **Secret Manager** | Passwords, session key, pseudonymisation key. |

**Rough monthly cost** (list prices, small team): Cloud SQL about $55, or $110 with high
availability; the dashboard on Cloud Run with one warm instance $15–25; jobs, scheduler,
storage, secrets and logging under $10. **About $80–150 a month.** Confirm with the
pricing calculator.

**Not moving yet:**
- **BigQuery.** Postgres serves every view in under 2 s at 1M rows. Moving means rewriting
  SQL and marts, worth it only at roughly 100× the data.
- **Cloud Composer.** Managed Airflow costs about $350+ a month for one weekly job.
  Revisit when several pipelines depend on each other.
- **Direct API extracts** from Salesforce and finance. File exports are what source teams
  produce today; automate once those exports are stable and owned.
