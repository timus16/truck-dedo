# Truck Dede - WhatsApp CRM functional spec

Related: [02-data-model.md](../02-data-model.md) (CRM tables), [04-deployment.md](../04-deployment.md) (env + deploy),
[../db/init.sql](../db/init.sql) (CRM schema + seed). Studio code: `studio/app/crm/`.

The CRM lives entirely inside the **studio** service (port 8005, `/crm*` routes) and is
driven by two scheduler tasks (`crm_due_tasks` every 15 min, `crm_stale_deals` daily at 09:00).

---

## Phases

| Phase | Scope |
|-------|-------|
| **1 - Contacts** | `POST/GET/PUT/DELETE /crm/contacts`, search (`q`), tag filter, lead status, owner. |
| **2 - Deals + pipeline** | `POST/GET/PUT /crm/deals`, `GET /crm/pipeline` (stages grouped with deals, sorted by `sort_order`). |
| **3 - Tasks** | `POST/GET/PUT /crm/tasks`, status/owner/overdue filters, completion sets `completed_at`. |
| **4 - Notes + activity** | `POST/GET /crm/notes/{contact_id}`, `GET /crm/contacts/{id}/activity` (messages + tasks + notes, newest first). |
| **5 - Broadcast + automation** | `POST/GET /crm/broadcast` (all contacts or by tag), scheduler due-task reminders + stale-deal follow-up tasks. |

---

## Data model (tables / columns)

All tables are created by `db/init.sql` and mirrored in `truckde_shared.models`.

**contacts**
- `id` UUID PK, `phone_whatsapp` VARCHAR(32) UNIQUE NOT NULL, `name` VARCHAR(160), `email` VARCHAR(255), `company` VARCHAR(160), `tags` JSONB default `[]`, `owner_id` VARCHAR(80) default `'sales'`, `lead_status` VARCHAR(40) check `lead/prospect/customer/archived` default `'lead'`, `created_at`, `updated_at`.

**deal_stages**
- `id` UUID PK, `name` VARCHAR(80) UNIQUE NOT NULL, `sort_order` INT default 0, `color` VARCHAR(20) default `#6366f1`, `is_default` BOOLEAN default false.
- Seed: New Lead(1), Contacted(2), Qualified(3), Negotiation(4), Won(5), Lost(6).

**deals**
- `id` UUID PK, `contact_id` UUID FK -> contacts, `title` VARCHAR(255), `value_usd` NUMERIC(12,2) default 0, `stage` VARCHAR(80) default `'New Lead'`, `status` VARCHAR(20) check `open/won/lost` default `'open'`, `expected_close` DATE, `owner_id` VARCHAR(80) default `'sales'`, `created_at`, `updated_at`.

**tasks**
- `id` UUID PK, `contact_id` UUID FK -> contacts, `deal_id` UUID FK -> deals, `type` VARCHAR(40) check `call/meeting/whatsapp/followup/other` default `'followup'`, `title` VARCHAR(255), `description` TEXT, `due_at` TIMESTAMPTZ, `status` VARCHAR(20) check `open/done/overdue` default `'open'`, `owner_id` VARCHAR(80) default `'sales'`, `attempts` INT default 0, `last_error` TEXT, `created_at`, `completed_at`.

**notes**
- `id` UUID PK, `contact_id` UUID FK -> contacts NOT NULL, `body` TEXT, `author` VARCHAR(160) default `'sales'`, `created_at`.

**broadcasts**
- `id` UUID PK, `message` TEXT, `sent_by` VARCHAR(160) default `'sales'`, `total` INT default 0, `sent_count` INT default 0, `failed_count` INT default 0, `sent_at` TIMESTAMPTZ.

**broadcast_recipients**
- `id` UUID PK, `broadcast_id` UUID FK -> broadcasts, `contact_id` UUID FK -> contacts, `status` VARCHAR(20) check `pending/sent/failed` default `'pending'`, `provider_message_id` TEXT, `error` TEXT, `sent_at`.

Activity reads `message_events` (joined via `conversations.phone_whatsapp == contact.phone_whatsapp`) plus `tasks` and `notes` for the contact, merged and sorted by `created_at` descending.

---

## Flows

### Inbound WhatsApp -> contact -> activity
1. Gateway receives an inbound WhatsApp message, upserts a `conversation` keyed by `phone_whatsapp` and appends a `message_event` (direction `in`).
2. Operator (or gateway) creates a `contact` with the same `phone_whatsapp` via `POST /crm/contacts`.
3. `GET /crm/contacts/{id}/activity` merges that contact's inbound/outbound messages, linked tasks, and notes into one chronological feed (newest first).

### Broadcast
1. `POST /crm/broadcast` with `{ message, contact_ids?, tag? }`.
2. When neither `contact_ids` nor `tag` is given, recipients = **all contacts**.
3. When `tag` is given (and no `contact_ids`), recipients = contacts whose `tags` contain the tag.
4. One `broadcast` row is created plus one `broadcast_recipient` per contact (status `pending`). `broadcast.total` = recipient count; `sent_count`/`failed_count` start at 0.
5. `GET /crm/broadcast/{id}/recipients` lists per-recipient delivery status.
6. Sending: real WhatsApp send via `WhatsAppClient` when `WHATSAPP_TOKEN` is set; dry-run (logged only, no network) when the token is empty. Broadcast recipients are left `pending` in this version — the send step is invoked by the operator/gateway, not by the broadcast endpoint itself.

### Due-task reminder (`crm_due_tasks`, every 15 min)
- Picks `tasks` where `status='open'` and `due_at <= now`, joined to `contact.phone_whatsapp`.
- Sends `CRM reminder: {title}` via WhatsApp to the contact's phone.
- On success: `status='done'`, `completed_at=now`, records a `reply` KPI event (tracked to PostHog if configured).
- On `WhatsAppError`: `attempts++`, `last_error` stored; if `attempts >= 3`, `status='overdue'`; otherwise stays `open` for retry.
- Tasks without a contact phone are skipped.

### Stale deal (`crm_stale_deals`, daily 09:00)
- `CRM_STALE_DEAL_DAYS` (default `7`) days cutoff = `now - N days`.
- Finds `deals` where `status='open'`, `stage not in (Won, Lost)`, `updated_at < cutoff`.
- Creates a `followup` task `Stale deal: {title}` due tomorrow, linked to the deal's contact/owner.
- Recently updated deals are untouched.

---

## Metabase SQL cards

Run in Metabase (native questions) or `psql "$DATABASE_URL"` against the `truckdedo` database.

### Pipeline value by stage
```sql
SELECT ds.name                           AS stage,
       ds.sort_order                     AS sort_order,
       count(d.id)                       AS deal_count,
       coalesce(sum(d.value_usd), 0)     AS pipeline_value_usd
FROM deal_stages ds
LEFT JOIN deals d ON d.stage = ds.name AND d.status = 'open'
GROUP BY ds.id, ds.name, ds.sort_order
ORDER BY ds.sort_order;
```

### Deals won vs lost
```sql
SELECT status,
       count(*)                                   AS deal_count,
       coalesce(sum(value_usd), 0)                AS value_usd,
       count(*) FILTER (WHERE updated_at > now() - interval '30 days') AS last_30d
FROM deals
GROUP BY status
ORDER BY status;
```

### Average response time (inbound to first outbound reply)
```sql
SELECT avg(extract(epoch FROM (m_out.created_at - m_in.created_at))) / 60.0 AS avg_response_minutes
FROM message_events m_in
JOIN message_events m_out
  ON m_out.conversation_id = m_in.conversation_id
 AND m_out.direction = 'out'
 AND m_out.created_at > m_in.created_at
WHERE m_in.direction = 'in'
  AND NOT EXISTS (
    SELECT 1 FROM message_events m_mid
    WHERE m_mid.conversation_id = m_in.conversation_id
      AND m_mid.direction = 'out'
      AND m_mid.created_at > m_in.created_at
      AND m_mid.created_at < m_out.created_at
  );
```

### Broadcast volume
```sql
SELECT date_trunc('day', created_at) AS day,
       count(*)                      AS broadcasts,
       coalesce(sum(total), 0)       AS recipients,
       coalesce(sum(sent_count), 0)  AS sent,
       coalesce(sum(failed_count), 0) AS failed
FROM broadcasts
GROUP BY 1
ORDER BY 1 DESC;
```

---

## Deployment notes

- The CRM runs inside the **studio** container (port 8005 in compose; its own public URL on Render/Fly). **No extra port** is required.
- Studio env: `DATABASE_URL`, `STORAGE_BACKEND` (default `local`), `UPLOAD_DIR`, `LLM_SERVICE_URL`, `WHATSAPP_TOKEN`/`WHATSAPP_PHONE_NUMBER_ID`/`WHATSAPP_GRAPH_VERSION`, `META_ACCESS_TOKEN`/`META_API_VERSION`/`META_PAGE_ID`/`META_IG_USER_ID`, `STUDIO_BASE_URL`, plus CRM vars below.
- CRM-specific env vars:
  - `CRM_DEFAULT_OWNER` (default `sales`) - owner assigned to new CRM records when none is given.
  - `CRM_STALE_DEAL_DAYS` (default `7`) - days of inactivity after which a deal is stale.
- `META_ACCESS_TOKEN` + `META_PAGE_ID`/`META_IG_USER_ID` are **optional** for social auto-publish; without them Facebook/Instagram publish is draft-only.
- `WHATSAPP_TOKEN` is optional: empty = dry-run (messages logged, not sent). Set the four `WHATSAPP_*` vars for real WhatsApp sending (broadcasts and due-task reminders).
- `R2_*` vars are optional; studio defaults to local file storage. R2 only needed for persistent studio uploads on Render's ephemeral disk.
- Re-apply schema/seed after deploy if needed: `psql "$DATABASE_URL" -f db/init.sql` (idempotent).
- CRM pages: `GET /crm` (kanban dashboard), `GET /crm/contacts`, `GET /crm/deals`, `GET /crm/pipeline`, `GET /crm/tasks`, `GET /crm/notes/{contact_id}`, `POST /crm/broadcast`.
- After a Render deploy, run `make ingest` only if RAG is used; CRM itself needs no build step beyond the studio redeploy.
