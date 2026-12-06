# Sample messages

Fictional HL7 v2.5.1 ADT messages. No real patient data. Phone numbers use the 555-01xx range
reserved for fiction. Segments are separated by carriage returns, as the standard requires, so
most editors show each file as one line. To read one, run `tr '\r' '\n' < samples/adt_a01_admit.hl7`.

| File | Event | Expected ACK | What it tests |
|---|---|---|---|
| `adt_a01_admit.hl7` | A01 admit | AA | A clean admission |
| `adt_a08_update.hl7` | A08 update | AA | Same patient and visit: new address, phone and bed |
| `adt_a03_discharge.hl7` | A03 discharge | AA | Same visit, with a discharge time (PV1-45) |
| `adt_a01_messy.hl7` | A01 admit | AA + warning | Several patient IDs (one empty), a legal name plus a maiden name, birth year only, an unknown sex code, an escaped `&` in the address, an explicit null (`""`), no UTC offset, and a custom Z-segment |
| `bad_missing_patient_id.hl7` | A01 admit | AE | No patient identifier (PID-3) |
| `bad_invalid_birth_date.hl7` | A01 admit | AE | Birth date with month 13 |
| `bad_discharge_without_date.hl7` | A03 discharge | AE | Discharge without a discharge time |
| `bad_unsupported_order.hl7` | ORM^O01 order | AR | A message type this service does not handle |
