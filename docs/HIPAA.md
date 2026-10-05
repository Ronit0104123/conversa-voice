# Before real patient data: HIPAA checklist

The demo uses a fictional clinic and fictional patients. Work through this list
before any real PHI flows through the system. It is an engineering checklist,
not legal advice; involve your compliance counsel.

## Vendors (Business Associate Agreements)
- [ ] BAA signed with **every** vendor that touches audio or text:
      Deepgram (Enterprise), Anthropic (BAA-eligible plan with zero data
      retention), Cartesia (Enterprise), Twilio (HIPAA-eligible account), and
      your hosting provider.
- [ ] Model-improvement / training opt-outs enabled (e.g. Deepgram `mip_opt_out`).
- [ ] Only HIPAA-eligible regions and endpoints configured.

## Access control
- [ ] Put `/dashboard` and `/api/sessions*` behind SSO with role-based access.
- [ ] Restrict CORS (`--allowed-origins`) to your own domains.
- [ ] Enable WebSocket token auth for telephony (`--ws-auth token`).

## Data
- [ ] Move from SQLite to managed Postgres with encryption at rest and backups.
- [ ] Define retention for transcripts and recordings; purge on schedule.
- [ ] Audit log of every read of call data (who, what, when).
- [ ] Keep PHI out of application logs (log levels, structured-log scrubbing).

## Agent behaviour
- [ ] Clinical leadership has reviewed and approved the prompt's emergency and
      no-medical-advice rules.
- [ ] An eval suite covers red-flag symptoms, identity mismatches, a caller
      asking about another patient, and prompt injection. It runs on every
      prompt or model change.
- [ ] Human escalation paths (nurse line, front desk) are tested end to end.
- [ ] The AI disclosure at the start of each call meets your state's requirements.
