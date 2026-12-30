# PLAN — Agentic Test Analiz Sistemi (v2 · Sanitized Şablon)

> Bu dosya gerçek projenin canlı planının kart bilgisi içermeyen kısa özetidir.
> Gerçek kart verileri bu klasörde yer almaz; örnek veri sentetik `DEMO-01` (`90000001`).

## 1. Vizyon

Bir kart + test numarası verildiğinde operatöre kanıta dayalı altı sorunun cevabını üretmek:

| # | Soru | Dayanak |
|---|------|---------|
| Q1 | Bu testte fiziksel olarak ne yapıldı? | `full.json` adım metni/limit/Setup akışı |
| Q2 | Şematik karşılığı hangi blok/ağ? | `analyzedschems` blokları + netlist |
| Q3 | Testin amacı ve özeti ne? | Q1+Q2 sentezi |
| Q4 | Hangi malzemeleri hangi bacaklarıyla kontrol ediyor? | Blok bileşenleri + pin-net haritası |
| Q5 | Test kalırsa hangi malzeme hangi sırayla kontrol edilmeli? | Topoloji + `fault_hints` + muhakeme |
| Q6 | Önceki/sonraki testlerin etkisi ne? | Akış topolojisi + koşullu eleme |

## 2. İlke

**Akıl ajanda, el araçta.** Deterministik kod yalnızca kanıt çıkarır ve yürütür;
yorumu analist worker yazar, bağımsız verifier denetler, deterministik kapılar
guardrail sağlar.

## 3. Katmanlar

- **Katman A — Controller / Card Synthesis:** `full.json` akışı + `PreCond` + blok/güç
  özeti → `condition_card` ve kart özeti.
- **Katman B — Analist Worker:** Q1–Q6 JSON üretir; her ref/net'i `get_component`,
  `get_net`, `resolve_ref`, `get_block`, `get_power`, `get_prior` araçlarıyla doğrular.
- **Katman C — Verifier:** limit/birim/kaynak/mod/kapsam/Q6/bağlam açısından denetler;
  major/critical varsa onarım turu tetikler.
- **Katman D — Deterministik Guardrail:** limit/birim, yasak kontrol, Q4/Q5/Q6
  tutarlılığı, occurrence bağlamı vb.
- **Katman E — Blok Denetleyici:** aynı test ailesindeki analizleri topluca denetler,
  gerekirse `agentic.escalate_test` ile thinking açık tekrar tur başlatır.

## 4. Veri akışı

```
data/analyzedschems/<kart>_analyzedschems.json ──┐
data/testseqs/<kart>_full.json ──────────────────┼─> evidence.condition_card
data/netlists/netlist_<kart>.json (referans) ────┘
data/boms/<kart>_bom.xlsx (referans)
data/datasheets/*.json (kullanılan malzemelerin public datasheet özetleri)
                         │
                         ▼
      agentic.run_test -> output/agent/{cache,results}/<kart>/<test>.json
                         │
                         ▼
      agentic.render -> docs/analysis/<kart>/agentic_<kart>.md
```

## 5. Veri modeli (özet)

- `analyzedschems`: `blocks[]`, `components[]` (refdes, block_id, type, value, role,
  pins[{pin,net}], populated, mpn), `verified_rails[]`, `test_knowledge`
  (`power_tree`, `expected_measurements`, `fault_hints`, `test_points`,
  `dc_operating_points`, `test_access`), `discrepancies`, `uncertainties`.
- `testseqs/*_full.json`: `steps[]` (`order`, `grup`, `step_id`, `is_numbered`,
  `description`, `aciklama_metni`, `tip`, `module`, `limit`, `ayarlar`, `sekanslar`).
- `condition_card`: `card`, `test`, `mode`, `facts`, `nets`, `test_points`,
  `named_components`, `power`, `flow`, `prior_tests`, `context_pack`, `forbidden`,
  `facts_key_refs`, `facts_probe_points`, `card_known_refs`, `card_blocks`.
- `test_analysis`: `q1..q6`, `facts`, `q4[{ref,pin,reason}]`, `q5[]`, `claims[]`,
  `conditional[]`, `flags[]`, `open_questions[]`.

## 6. Kurallar (özet)

- `full.json` tek TestStand kaynağıdır; `numbered.json` kullanılmaz.
- Aynı `step_id` farklı sekans/açıklama ile ayrı occurrence olabilir.
- Limit/birim `condition_card.facts` ile birebir kullanılır; limit çelişkisi
  (`conflict`) ve sembolik limit (`symbolic`) ayrıca belirtilir.
- `forbidden` listesi test moduna göre yasak kontrolleri verir; liste dışı mutlak
  yasak uydurulmaz.
- Q4 her satırda tek ref + pin + gerekçe; Q5 yalnız kanıt kapsamındaki ref'lerle
  sıralı tanılama protokolü; Q6 önceki/sonraki ayrımı korur.
- Kullanıcı metinlerinde Q1–Q6/uid/occurrence gibi iç kısaltmalar kullanılmaz.
- API kimliği yalnız `.env` dosyasından okunur; repoya eklenmez.

## 7. Örnek veri seti

Sentetik `90000001` (`DEMO-01`) kartı: 5 gerçek malzeme (FB1, D1, U1, C1, U2),
3 blok, 8 net, 7 numaralı test (açık devre/kısa devre direnç, gerilim, akım,
monitor, sıcaklık). Detaylar `README.md` ve `data/` içindedir.

## 8. Gelecek planı

Henüz yapılmamış işler.

### 8.1 Susan modelde kaldığı yerden devam

**Durum:** Bekliyor, kodlanmadı. Karar iç hattaki gözleme göre verilecek:

1. Canlı ekranda kanalın yanında "düşünüyor" yazısı çıkıyor mu? Çıkıyorsa sunucu
   düşünme metnini cevaptan ayrı gönderiyor demektir.
2. "2. deneme" ne sıklıkta görünüyor? Nadirse bu işe gerek olmayabilir.
3. Susan kanal en son ne yapıyordu: düşünüyor muydu, cevap mı yazıyordu?

**Bugün:** Model sessizlik sınırı boyunca hiç veri göndermezse istek kesilir ve baştan
gönderilir. Önceki araç sorguları korunur, yalnız yarım kalan son cevap kaybolur.

**Yapılacak:** Yarım kalan metin saklanır, sonraki denemede modele geri verilir.
Davranış, modelin hangi aşamada sustuğuna bağlıdır:

| Sustuğu aşama | Sonraki deneme |
|---------------|----------------|
| Cevap yazarken | Yarım cevap geri verilir, model kaldığı yerden sürdürür |
| Düşünürken | O ana kadarki düşünce not olarak verilir, "buradan sürdür" denir; tutmazsa baştan denenir |
| Hiç başlamadan | Kaybedilen bir şey yoktur, baştan denenir |

- Birleşen cevap bozuk çıkarsa (ör. geçersiz JSON) bugünkü gibi baştan denenir.
- Canlı ekranda "sessiz" yerine "düşünürken sustu" veya "cevap yazarken sustu" yazar;
  aynı aşama bilgisi `call_times.jsonl` kaydına da içeriksiz olarak eklenir.

**Belirsiz:** Düşünürken susan modelin devam edip edemeyeceği sunucuya bağlıdır, yalnız
iç hatta görülebilir.

**Not:** KartUzman'da benzer yöntem yalnız çıktı sınırına takılıp kesilen cevap için var;
model susunca orada da istek baştan gönderilir.

### 8.2 Kalabalık grupları eşit bloklara bölme

**Durum:** Kararlaştırıldı, kodlanmadı. **Zamanı:** 29 Aralık 2026, iç hatta süren koşu
bitince ve yeni karta geçmeden önce.

**Bugün:** Blok denetleyici bir grubu sırayla 15'erli böler, artan testler küçük bir son
blokta kalır.

**Yapılacak:** Bir blokta yine en çok 15 test olur, blok sayısı değişmez, testler bloklara
eşit dağıtılır:

| Gruptaki test | Bugün | Yeni |
|---------------|-------|------|
| 34 | 15, 15, 4 | 12, 11, 11 |
| 16 | 15, 1 | 8, 8 |
| 15 ve altı | tek blok | tek blok |

**Neden koşu arasında:** Bölünme değişince 15'ten kalabalık gruplardaki eski blok
denetimleri yeni bloklara uymaz ve bir kez yeniden yapılır. Test analizleri yeniden
yapılmaz.

### 8.3 Aynı cevabı tekrar tekrar yazmaya takılan modeli erken durdurma

**Sorun:** Model bir cevabı yazarken veya düşünürken döngüye girer: aynı cümleleri ya da
aynı muhakemeyi tekrar tekrar yazar, sonuca varıp cevabı bitiremez. Sürekli veri gönderdiği
için zaman aşımına uğramaz; ekranda çalışıyor görünür ama ilerlemez. Test, cevap token
sınırına gelene kadar bekler, bu saatler sürebilir. Bu, modelin sustuğu durumdan (8.1)
farklıdır: orada hiç veri gelmez.

**Durum:** Ertelendi, kodlanmadı. **Neden:** gerçekten düşünen bir ajanı yanlışlıkla
durdurma riski.

**Gözlem (29 Aralık 2026, iç hat):** Aynı gün iki kez görüldü.

1. İkinci turda düşünmesi açık bir verifier 1,5 saati geçti, sürekli aynı şeyleri yazıyordu.
   Cevap 100.000 token sınırında kesildi ve 150.000 ile yeniden soruldu. Çıktı sürekli
   kendini tekrar ettiği için verifier'ı elle yeniden başlatmaya karar verildi.
2. Daha sonra uzun süre oyalanan bir verifier'ın da aynı biçimde takılı kaldığı görüldü.

**Bugün:** Tekrar yalnız cevap sınırda kesilince aranır ve yalnız neredeyse birebir tekrar
yakalanır (`runner._repeats`). Yakalanmazsa soru sınırın 1,5, sonra 2 katıyla yinelenir.

**Öneri:** Tekrar, model yazarken yakalanır ve cevap hemen kesilir. Aynı soru bir kez
düşünme kapalı sorulur; o da olmazsa test "incele"ye düşer. Tekrar etmeyen uzun cevapta
bugünkü sınır artışı kalır.

**Ele alınırsa önce:** Eşiği ayarlamak için gerçek bir tekrar örneği gerekir; haklı olarak
benzer satırlar yazan cevap kesilmemeli.

### 8.4 Sonuçlar'da "Geçmiş" bölümü

**Durum:** Kararlaştırılmadı, kodlanmadı; önce konuşulacak.

**Bugün:** Sonuçlar ekranı testin yalnız son hâlini gösterir. Eski turlar ve koşular
`output/agent/work/<kart>/<test>.jsonl` (analist) ve `<test>_verify.jsonl` (verifier)
dosyalarının sonuna eklenir, silinmez; ama ham kayıttır ve tarih, saat taşımaz.

**Öneri:** Sonuçlar'da testin altına "Geçmiş" bölümü eklenir: eski analizler ve
verifier'ın itirazları tarihiyle, okunur hâlde çıkar.

- Bunun için kayıtlara tarih ve saat eklenir; o güne kadarki kayıtlar tarihsiz görünür.
- Yeniden başlatırken yarıda kesilen cevap bu dosyalara girmez, yalnız koşunun
  `events.jsonl` dosyasındadır; Geçmiş'te gösterilip gösterilmeyeceği konuşulacak.

### 8.5 Verifier hâlâ aynı cevabı tekrar tekrar yazmaya takılıyor mu? (ikinci kontrol)

**Durum:** Bekliyor. **Zamanı:** yeni sıcaklık ayarıyla iç hatta yapılacak ilk koşudan sonra.

**Sorun:** 8.3'te anlatılan döngü: verifier denetimi bitirip sonuç vermek yerine aynı metni
tekrar tekrar yazar ve test orada takılı kalır. 29 Aralık 2026'da iki kez görüldü, ilk önlem
olarak sıcaklık artırıldı. Bu madde, önlemin işe yarayıp yaramadığına bakmaktır.

**Bugün:** Düşünen çağrılar 29 Aralık 2026'dan beri 0 yerine 0,6, testin üçüncü ve sonraki
turları 1,0 sıcaklıkla gider (`THINKING_TEMPERATURE`, `THINKING_TEMPERATURE_LATE`). "Verifier'ı
yeniden başlat" düğmesi ilk turda 0,6, sonraki turlarda 1,0 kullanır. Bunun
döngüyü azaltması beklenir, bitireceği kesin değildir; gerçek modelle henüz ölçülmedi.

**Bakılacak:**

1. Canlı ekranda uzun süren bir verifier'ın yazdığı metin ilerliyor mu, yoksa aynı cümleler
   dönüp duruyor mu? Uzun sürmesi tek başına döngü sayılmaz.
2. `output/agent/call_times.jsonl` içinde `kind` alanı `verifier` olan satırlar: 0 ve 0,6 /
   1,0 sıcaklıkta süre (`seconds`) ve çıktı (`tokens_out`) nasıl değişti? Sıcaklık yazmayan
   eski satırlar 0 sayılır; yalnız elle yeniden başlatılan verifier 0,6 ile gitmiş olabilir.

**Sonuca göre:**

| Görülen | Yapılacak |
|---------|-----------|
| Takılan verifier yok | Bu madde ve 8.3 kapanır |
| Yine takılıyor | Dönüp duran metin örnek olarak saklanır, 8.3 (erken durdurma) yeniden ele alınır |
