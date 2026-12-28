# prompts/

Sistem promptları:

- `_ortak.md` — bütün ajanlara eklenen ortak bölüm: tecrübeli mühendis rolü, okuyucu ve Türkçe kuralı
- `analyst_system.md` — analist kişiliği + Q1–Q6 metodolojisi + kanıt kuralları
- `verifier_system.md` — bağımsız doğrulama ve `det_reviews` hakemliği
- `card_synthesis_system.md` — kart seviyesi ön blok sentezi
- `block_controller_system.md` — aile tutarlılık denetçisi
- `block_change_system.md` — denetlenmiş ailede yalnız değişen testin çelişki kontrolü

Değişen her prompt sürümü bu klasörde tarihli yedeklenir (`analyst_system.v2.md` gibi)
ve `plan.md` günlüğüne gerekçesi yazılır. Gerçek kartlara ait few-shot örnekler bu
klasörde tutulmaz; gerekiyorsa `agent/golden/` altına sentetik/anonim örnek eklenir.
