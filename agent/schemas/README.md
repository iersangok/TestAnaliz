# schemas/

- `condition_card.schema.json` — `evidence.condition_card` çıktısı
- `test_analysis.schema.json` — Q1–Q6 analiz kaydı
- `validation.schema.json` — verifier verdict şeması

Şema, altın üslup kararlarını (plan.md §6) yapısal olarak da güvenceler:
malzeme listesi `refdes` başına AYRI nesne olmalı (virgülle birleştirilmiş isim
kabul edilmesin). Gerçek kartlara ait golden/analiz örnekleri bu kopyada yoktur.
