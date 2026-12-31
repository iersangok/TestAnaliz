# Test Analiz — Agentic Kart Test Analiz Sistemi (v2 · Sanitized Şablon)

Elektronik kart test standlarının (TestStand) test akışlarını, kart şemasının blok/malzeme
analiziyle eşleştirerek **kanıta dayalı test analizi** üreten ajan tabanlı sistem.

Bu klasör, gerçek projenin **temizlenmiş çalışma kopyasıdır**:

> **Veri güvenliği notu:** Burada gerçek kartlara ait şematik, BOM, netlist, test akışı
> veya test analizi çıktısı **yoktur**. Tüm gerçek veriler dışarıda bırakılmıştır; yapıyı
> ve akışı göstermek için tamamen sentetik **`DEMO-01` (`90000001`)** kartı üretilmiştir.
> `data/datasheets/` altında yalnızca bu örnek kartta kullanılan 5 gerçek ticari malzemenin
> herkese açık üretici datasheet JSON'ları vardır. `.git` geçmişi taşınmamıştır.

---

## 1. Proje ne yapıyor?

Bir kart ve bir test numarası verildiğinde operatöre/bakım mühendisine şu altı sorunun
cevabını **kanıt göstererek** üretir:

| # | Soru | Cevabın dayanağı |
|---|------|------------------|
| Q1 | Bu testte **fiziksel olarak ne yapıldı**? (hangi hat, hangi ölçüm, hangi limit) | `data/testseqs/*_full.json` adım metinleri, limitler, Setup/Cleanup, `PreCond` |
| Q2 | Testin **şematik karşılığı** hangi blok/ağ? | `data/analyzedschems/` blokları + `data/netlists/` pin-net haritası |
| Q3 | Testin **amacı ve özeti** ne? | Q1 + Q2 sentezi |
| Q4 | Test hangi **malzemeleri** hangi bacaklarıyla kontrol ediyor? | Blok bileşenleri, pin→net, ölçüm noktası zinciri |
| Q5 | Test **kalırsa** hangi malzeme hangi **sırayla** kontrol edilmeli? | Topoloji, `fault_hints`, güç ağacı, ölçüm niyeti |
| Q6 | **Önceki/sonraki testlerin etkisi** ne? | Akış topolojisi, `prior_tests`, `state_actions`, koşullu eleme |

Temel ilke: **“Akıl ajanda, el araçta.”** Deterministik Python kodu yalnızca veriyi okur,
kanıt paketini üretir, kayıt/cache işlerini yönetir ve guardrail uygular; yorumu ve tanı
muhakemesini AI analist ajanı yapar, bağımsız AI verifier denetler.

### Neden ajan tabanlı?

Eski yaklaşımda (bkz. `src_legacy/`) tüm akıl Python kurallarına gömülüydü: hangi
malzemenin önemli olduğu, hangi önerinin yazılacağı sabit şablonlarla belirleniyordu.
Bu, bağlamı kaçıran ve her testte benzer klişeler üreten bir yapı doğuruyordu. Yeni
yaklaşımda:

- deterministik katman yalnızca **olguları** çıkarır: limit, birim, net, pin, önkoşul,
  tekrar/occurrence, güç ağacı;
- AI analist testin fiziğini ve topolojisini araç çağırarak doğrular;
- AI verifier bağımsız olarak analizi denetler ve düzeltme talimatı üretir;
- Blok Denetleyici (eski adı **Layer E**) aynı test ailesindeki analizleri topluca
  tutarlılık açısından denetler.

---

## 2. Katmanlar / bloklar

Sistem beş ana katmandan oluşur:

### Katman A — Controller / Kanıt çıkarıcı (`agent/evidence.py`)

Girdi dosyalarını okur ve her test için `condition_card` üretir:

- `data/analyzedschems/<kart>_analyzedschems.json` içindeki blokları, malzemeleri,
  pin→net bağlantılarını, `verified_rails`, `power_tree`, `expected_measurements`,
  `fault_hints`, `test_points`, `dc_operating_points` alanlarını yükler
  (`docs/analysis/_analiz_core.py` içindeki `AnCard`).
- `data/testseqs/<kart>_full.json` içindeki TestStand adımlarını gezer.
- **Occurrence modeli:** aynı `step_id` farklı açıklama/sekansla geçiyorsa ayrı
  occurrence olur; ilk occurrence anahtarı `step_id`, sonrakiler `step_id__<hash>`.
- **Akış sırası:** `module.sekans` / `calls_subsequence` alt-sekans bağları DFS ile
  gezilir; iç içe sekans yapısından kanonik test sırası çıkarılır.
- **Limit/olgu çıkarımı:** `olcumler` > `aciklama_metni` > `limit` alanı önceliğiyle
  limit, birim, mod (`voltage`, `current`, `unpowered_resistance`, `monitor`,
  `threshold_sweep`, `led`, `temp`, `hv`...) belirlenir; çelişki ve sembolik limit
  işaretlenir.
- **Ölçüm niyeti:** `verify_open`, `read_limit`, `verify_continuity`,
  `verify_short_path`, `measure`. `read_limit`, niyeti ajanın limitten ve ölçülen iki uçtan çıkaracağını
  söyler; kural bütün ajanlara `_ortak.md` ile gider.
- **Ölçülen hat (`net_search`):** hat test adında aynen yoksa gerilim adı da aranır ("3V3 Güç Testi" ->
  `/PWR_3V3`). O da olmazsa analist `find_net` ile arar ve varsayımını yazar (`measured_net`); aynı adlı testin hattı
  yalnız doğrulanmamış adaydır.
- **Şemada olmayan malzeme (`part_search`):** test adındaki U12 şematik analizde yoksa analiste söylenir; analist ne
  olabileceğini dayanağıyla çıkarır (`assumed_parts`) ve analizi yapar.
- **Üst başlıklar (`ust_basliklar`):** 202100 için 202000; daha üstteki 200000 yalnız test adından ve en yakın başlıktan hat veya
  malzeme çıkmadığında verilir. Çağrı zincirinden ve aynı sekanstaki
  numaradan bulunur. Test adında hat veya malzeme yoksa en yakın başlıktaki ad aday olur; testin kendi adı her zaman öndedir. Adı zaten
  sekans adında yazan başlık tekrarlanmaz. Testten hemen önceki numarasız adımlar `onceki_ayar_adimlari` alanındadır.
  Analist başka bir belirsizlikte `flow_around` ile bütün başlıkları ve önceki adımları kendisi alır.
- **Limit (`limit_search`):** testin kendi adımında limit yoksa çağırdığı alt sekansların ve ardından gelen numarasız adımların limitleri
  aday olur. Hemen önceki en çok 6 numarasız adımın limiti `onceki_adimlar` listesinde, teste ait olduğunun dayanağıyla (`destek`:
  ortak değişken, hat, malzeme, kanal, ad) verilir; önceki numaralı testin ölçümü girmez. Kalınca koşulan numaralı test yalnız ipucudur
  (`kalinca_kosulan_test`). Analist `find_steps` ile bütün test programını arayabilir. LED gibi limitsiz geçti/kaldı testlerinde bu alan yoktur.
- **Bilgi eksik:** hat veya malzeme düşünme açık ikinci aramadan sonra da dayanaksız kalırsa analist `info_missing` yazar: verifier
  çağrılmaz, tur açılmaz, test raporda `analiz_edilemedi` olur ve kullanıcıdan bilgi bekler. Limit eksikliği bunun nedeni olamaz.
- **Açık soru:** analiz yapıldıysa test onaylı kalır; cevapsız kalanlar raporda `questions` alanında, ekranda küçük "?" ile durur.
  Kullanıcı "Onayla" deyince işaret kalkar, soru metni kalır; onay geri alınabilir.
- **Hattan beslenenler (`power[].beslenenler`):** her malzeme gerçekte beslendiği hatla yazılır; hattı üreten girmez.
- **Bağlam paketi (`context_pack`):** `sequence_prior`, `setup_cleanup`,
  `preconditions`, `state_actions` (firmware/configure/LED/güç-role, relation=before/after),
  `prior_tests` (aynı net > ilişkili net > aynı sekans > aynı üst grup).
- **Cihaz durumu (`device_state`, `agent/device_state.py`):** akış, ajanlardan önce bir kez yürünür; her
  test için güç kaynağı, sinyal üreteci, yük, röle, DIO ve yazılımın ölçümden hemen önceki son bilinen
  durumu, kaynak adımıyla yazılır. Ayar değişene kadar geçerlidir. Röle, bağladığı cihazla birlikte
  değerlendirilir: "röleyi kapat" bağlantıyı kurar, "röleyi aç" keser. Koşula, döngüye veya çelişen adıma bağlı durum "belirsiz" yazılır. Kuralların
  okuyamadığı adımları (elle açılan anahtar, tanınmayan cihaz) ön analizci kart başına bir kez, 40'lık
  parçalarla yorumlar (`output/agent/cache/<kart>/_state_steps.json`); bu satırlar işaretlidir ve
  adımın metninde dayanağı yoksa kabul edilmez. Modelsiz görmek için:
  `python -X utf8 agent/device_state.py --card 90000001`
- **Bağlam koruması:** cihaz durumu ve komşu testlerin ağları ajanlara kanıttan ayrı, `YALNIZ_BAGLAM`
  başlığıyla gider; ölçülen ağı, limiti ve malzemeleri değiştiremez. Komşu testin ağını veya düzenek
  rölesini kendi kanıtı gibi yazan analiz geri döner, komşu teste dayanan blok bulgusu sayılmaz.
  Ayrı ayrı kapatmak için `DEVICE_STATE=0` / `NEIGHBOR_TESTS=0` ya da `--no-device-state` / `--no-neighbors`.
- Ayrıca ajan araçlarının kullandığı yardımcı sorgular: `get_component`,
  `get_net`, `resolve_ref`, `get_block`, `get_power`, `get_prior`, `card_summary`.

### Katman A2 — Card Synthesis (`agentic.synthesize`)

Kart başına bir kez çalışır (`_card_synthesis.json` cache'lenir) ve blok/güç/test akışı
özetinden şu bölümleri üretir:

- `working_logic_md` — kartın çalışma mantığı
- `power_md` — güç mimarisi
- `signal_md` — sinyal zinciri
- `test_flow_md` — test akışının genel resmi
- `power_rails` — ray/kaynak/giriş/kontrol/yük/sıra tablosu
- `claims`, `open_questions`

### Katman B — Analist AI ajanı (`agentic.analyst`)

Bir testin `condition_card`'ını ve sistem promptunu (`agent/prompts/analyst_system.md`)
alır, tool-calling döngüsüyle çalışır (`runner.run_tool_loop`):

- Sağlanan akılsız araçlar: `get_component`, `get_net`, `resolve_ref`, `get_block`,
  `get_power`, `get_prior`, `submit_analysis`.
- **Kanıt zorunluluğu:** analizde adı geçen her ref/net için ilgili aracın çağrılması
  ve sonucunun görülmesi gerekir; tool çağrıları `tool_evidence` defterine yazılır ve
  verifier'a taşınır.
- Model tool-calling döngüsünü `submit_analysis` çağırmadan bitirirse veya tur bütçesi
  dolarsa son bir araçsız turda toplanan kanıt özeti verilerek JSON çıktısı istenir.
- Çıktı şeması: `q1`, `q2`, `q3`, `q4[{ref,pin,reason}]`, `q5[]`, `q6_prev`, `q6_next`,
  `facts`, `conditional`, `claims`, `flags`, `open_questions`.
- `normalize_analysis` Türkçe teknik terimleri ve operatör dilini düzeltir; Q1–Q6/uid/
  iç occurrence anahtarı gibi iç kısaltmaları metinden temizler.

### Katman C — Bağımsız AI Verifier (`agentic.ai_verify`)

Analistin çıktısını `condition_card`, `tool_evidence` ve deterministik bulgularla birlikte
`agent/prompts/verifier_system.md` promptuyla denetler:

- Limit/birim/mod tutarlılığı, kaynak yönü, test noktası/ölçülen düğüm, Q4 kapsamı,
  Q5 ⊆ Q4 kapsamı, Q6 önceki/sonraki ayrımı, alaka, ezber cümle, operatör dili.
- Şüpheli ref/net/pin için verifier da araç çağırabilir.
- **`det_reviews` hakemliği:** deterministik guardrail'lerin ürettiği her bulgu için
  `true_positive` / `false_positive` kararı verir. `false_positive` işaretlenen bulgu
  onarımı tetiklemez; eşleşmeyen veya `true_positive` kalan bulgular korunur.
- `pass` alanı modelin beyanına değil, kalan kritik/major issue listesine göre yeniden
  hesaplanır (`model_pass` saklanır).

### Katman D — Deterministik Guardrail (`agentic.deterministic_issues`)

Analiz metnine karşı otomatik kontroller çalıştırır (`agent/evidence.py` destekli):

- limit/birim/mode uyuşmazlığı,
- `forbidden` listedeki yasak kontrollerin olumlu bağlamda önerilmesi,
- Q4 satırlarında ref yerine net adı yazılması / tekrar eden ref+pin,
- kanal testlerinde başka kanala ait ref kullanımı,
- pull-up/pull-down direncinin seri eleman gibi anlatılması,
- ray adını taşıyan (“isimdaş”) entegrelerin Q4'te eksik olması,
- ölçülen test noktası netinin analizde/açıklamada bulunmaması,
- Q4'ün ölçülen test noktası zinciriyle kesişmemesi,
- ezber “Öncelik: en ucuz...” cümlesi.

### Katman E — Blok Denetleyici (eski adı: Layer E) (`agent/block_controller.py`)

Tekil verifier bir testi incelerken, aynı **test ailesindeki** (genellikle aynı sekans)
testler arasındaki tutarsızlıkları ve kaçmış hataları topluca denetleyen aile
denetçisidir. `agent/layer_e.py` yalnızca eski import/CLI uyumluluğu için ince bir
yönlendirmedir.

Çalışma şekli:

1. **Aile çıkarımı:** `occurrence_specs` üzerinden `sekans_adi` → occurrence anahtarları
   gruplanır; yalnız sonucu olan testler işlenir.
2. **Parçalama:** aileler en çok `CHUNK=15` testlik eşit parçalara bölünür (34 test: 12, 11, 11); `TEST_WORKERS` kanalında paralel
   denetlenir. Sonuçlar `output/agent/block_controller/` altında
   `block_controller_<kart>_<aile>_<nn>.json` olarak tutulur.
   Eski `output/agent/layer_e/layer_e_*.json` dosyaları okunup yeni bulgu modeline
   otomatik normalize edilir (`state_version=2`).
3. **Dossier (kanıt özeti):** her test için sıra, sekans, mod, intent, ölçülen netler,
   Q4 özeti, Q5 ilk adımları, Q6 önceki/sonraki, prior testler, numbered_before,
   setup/cleanup, state_actions, cihaz durumu (ortak satırlar bir kez), komşu testlerin adı, verifier minor notları ve aggregate/container bilgisi
   sıkıştırılarak denetçiye verilir.
4. **AI aile denetimi:** `prompts/block_controller_system.md` ile düşünme (thinking) açık
   tool-calling turu (`max_rounds=4`) çalışır; gerekirse `get_component`/`get_net` ile
   kanıt doğrulanır.
5. **Bulgu durum modeli:** her bulgu `finding_id`, `test`, `occurrence_key`, `severity`,
   `issue`, `correction`, `area`, `status`, `eid`, `attempts`, `last_error`,
   `verifier_pass`, `repair_rounds`, `resolved_at` taşır.
   Durumlar: `major_open`, `minor`, `skipped_aggregate`, `escalated`, `resolved`,
   `already_escalated`, `failed`, `deferred_max_rounds`.
   `esc_done` yalnız tüm major bulgular terminal durumdaysa `true` olur.
6. **Eskalasyon:** major bulgular occurrence anahtarına göre gruplanır; ilgili teste
   `agentic.escalate_test(...)` ile thinking açık onarım turu başlatılır; feedback
   bulgudan üretilir, sonuca `triggers` (source=`block_controller`, `eid`, `finding_ids`)
   işlenir. Aynı test 2 kez geri gönderildiyse eskalasyon `deferred_escalations`'a yazılır,
   bulgu `deferred_max_rounds`, kart durumu `needs_review` olur. Grup başlıkları da
   aynı yoldan geri gönderilir; limit veya ölçüm eksikliği başlıkta bulgu sayılmaz (`area: eksik`, aile notuna yazılır).
   `skipped_aggregate` yalnız bu kuraldan önceki kayıtlarda bulunur.
   Bulgu verifier'a da bilgi olarak gider: kanıtla çelişmeyen düzeltmeyi geri aldırmaz, testler arası çelişkiye karar
   vermez. Verifier itiraz ederse analist sonraki turda bulguyu yine görür.
   **Kısa kontrol:** bloğun düzeltmeleri bitince blok kontrol eski ve yeni metni kendi bulgusuyla karşılaştırır
   (`prompts/block_fix_system.md`, araçsız tek çağrı). Bulgu sürüyorsa veya yeni çelişki varsa test aynı yoldan yeniden
   döner; test başına 2 geri gönderme hakkı bitince "incele" olur. Kontrol hata alırsa blok satırında yazar ve
   "Yeniden başlat" yalnız bu kontrolü yineler.
   Elle düzenlenen veya onaylanan test geri gönderilmez: bulgu `user_text` olur ve uyarı olarak gösterilir.
7. **Hızlı denetim:** denetimi bitmiş parçada en çok 3 test değiştiyse (yeniden analiz veya elle düzenleme) yalnız
   eski ve yeni metin diğer testlerle karşılaştırılır (`prompts/block_change_system.md`, araçsız tek çağrı). Limit, hat
   veya malzeme değiştiyse ya da model emin değilse parça baştan denetlenir. Eski hâl, parça dosyasındaki `snapshot`tır.
   Baştan denetimde değişen (en çok 3) ve elle yazılmış testlerin metni özetlenmez: eski ve yeni tam metin ile limit
   `DEGISEN_METINLER` olarak eklenir, böylece metinde değişen bir sayı veya bant da görülür.
8. **Kalıcılık:** mevcut chunk dosyaları tekrar koşuda cache'ten okunur; `force=True`
   yeniden denetler. Legacy (eski `layer_e`) dosyalar migration ile taşınır
   (`--legacy-scan`).
9. **Kapanış kapısı ve özet:** tüm parçalar birleştirilip
   `output/agent/block_controller/block_controller_summary_<kart>.json` yazılır.
   Özet; chunk dosyaları, bulgu durum sayıları, eskalasyon satırları ve sonuç
   kayıtlarındaki `block_controller` trigger'larının `eid`/`finding_ids` uzlaşmasını
   (`trigger_reconciliation`) içerir. İşlenmemiş major, `failed`, `major_open`,
   doğrulanmamış legacy chunk veya trigger uzlaşmazlığı varsa kart durumu
   `incomplete`, aksi halde `complete` olur.

### Katman F — Son Kontrol (`agent/final_control.py`)

Tüm testler ve Blok Denetleyici bittikten sonra çalışır:

- Eksik, girdisi değişmiş veya denetimden geçmemiş testleri `incele` olarak işaretler.
- AI, testleri yürütme sırasıyla 20'lik parçalarda birlikte okur, dil hatalarını düzeltir. Bulgusu önce testin blok
  kontrolüne gider (`agent/verdicts.py`): o tam metne, limite, cihaz durumuna ve şemaya bakıp "yanlış", "doğru" veya "kanıt
  yetersiz" der. Yalnız "yanlış" dediği test analiste gider; analist ve verifier gerekçeyi de görür. Öbür kararlarda son kontrol
  vazgeçer ya da yeni kanıtla bir kez daha sorar; ikinci soruda da anlaşılamazsa metin değişmez, test `incele` olur. Bulgu iki testi
  ilgilendiriyorsa her test kendi bloğuna sorulur, hangisi yanlışsa o düzeltilir. Blok kontrol cevap veremezse koşu durmaz,
  test `incele` olur; "Son kontrol" satırındaki Yeniden başlat yalnız cevapsız soruları yineler.
- "Yanlış" kararını kod da denetler: gösterilen cümle metinde yoksa veya testin limitiyse karar geçersizdir ve bir kez daha
  sorulur; belirsiz cihaz durumuna dayanan "yanlış", kanıt yetersiz sayılır.
- Kararların sayısı `final_control.verdicts` alanında, koşu çıktısında ve `son_kontrol_ozeti.txt` dosyasındadır; kart bilgisi içermez.
- `.env` içinde `FINAL_VIA_BLOCK=0` (veya blok kontrolün kapalı olması) eski akıştır: bulgu doğrudan analiste gider. Sayı, birim, malzeme, ağ veya olumsuzluk
  değiştiren dil düzeltmesi uygulanmaz, `rejected_edits` altında raporlanır.
- `docs/analysis/<kart>/agentic_<kart>.json` (arayüzün okuyacağı tek dosya) ve `.md` yazar.
- Analiste düzelttirdiği testlerin bloğu rapordan önce yeniden denetlenir; blok kontrol eski ve yeni metni karşılaştırır.
  Blok kontrol de metni değiştirtirse son kontrol o bölümü bir daha okur. Son kontrol bir testi en çok bir kez geri gönderir.
- Bulgular bütün bölümlerin okunmasını beklemez: testin bloğunu okuyan bölümler bitince, boş kanal varsa blok kontrole hemen sorulur, onaylanan test hemen analiste gider. Boş
  kanal önce okunmamış bölüme verilir. Bölümler ortak test okumadığı için erken düzelen test başka bölümü yeniden okutmaz;
  düzeltilen testlerin blokları, hepsi bitince tek seferde denetlenir.
- Bir test değişince yalnız onun bulunduğu 20'lik bölüm yeniden okunur.
- Her bölüm okununca ve geri gönderilen her test bitince `_final_control.json` yazılır (`sig` boş, `chunk_sigs` okunan
  bölümler). Koşu durdurulursa sonraki koşu yalnız eksik ve testi değişmiş bölümleri okur, gönderilmemiş bulguları gönderir.
  Bunu yapmayan eski sürümde duran koşunun bölümleri, metin değişmediyse model günlüğünden geri alınır.
- `--no-final-control` yalnız AI adımını atlar.

### Context Gates (`agent/context_gates.py`)

Bağlam ve occurrence kalitesini denetleyen deterministik kapılar:

- `occurrence_collision`: aynı `step_id` farklı açıklama/sekansla geçiyorsa ayrı
  occurrence anahtarları üretildiğini ve her testin sonucunun olduğunu kontrol eder.
- `context_completeness`: `sequence_prior`, `setup_cleanup`, `state_actions`,
  `prior_tests` (özellikle `same_net` satırları) context_pack'te eksiksiz mi?
- `state_sensitive_check`: LED/yazılım/configure gibi durum-duyarlı testlerde durum
  adımı yoksa analizin `open_questions` alanında zorunlu not var mı?

---

## 3. Akış: ilk aşamadan çıktıya

```
Veri katmanı
  analyzedschems + testseqs(*_full.json) + netlist + bom + datasheets
        │
        ▼
Katman A: evidence.condition_card  ──►  Katman A2: card synthesis (kart başına 1 kez)
        │                                      │
        ▼                                      │
Katman B: analist ajanı (tool loop)            │
        │  analysis + tool_evidence             │
        ▼                                      │
Katman C: verifier ajanı (det_reviews hakemliği)│
        │  pass? ── hayır ──► onarım turu (thinking açık, max 2)
        ├── evet ───────────► sonuç kaydı (cache + results)
        ▼
Katman D: deterministik guardrail (her turda)
        │
        ▼
Katman E: Blok Denetleyici (aile denetimi → gerekirse escalate_test)
        │
        ▼
Birleştirme / Render: kart sentezi + test sonuçları + bulgular + doğrulama
        │
        ▼
docs/analysis/<kart>/agentic_<kart>.json + .md  +  docs/reviews/agentic_validation_<tarih>.md
```

### Turlar ve onarım mantığı

- **Paralellik (`agent/lanes.py`):** tek sayı, `TEST_WORKERS` (varsayılan 6), aynı anda çalışan bütün ajanları sınırlar: analist,
  verifier, blok kontrol ve son kontrol. Her testi kendi analist ve verifier ajanı işler; aynı testte verifier analisti bekler.
- **Bloklar bütün testleri beklemez:** blok, kendi testlerinin hepsi bitince ilk boşalan kanala, sırada bekleyen öbür testlerden önce
  girer. Son kontrol bütün blokları bekler. Sonucu çıkmayan test bloğundan çıkarılır, kalanlar yine denetlenir.
- **Thinking ayarı** her çağrıda açıkça gönderilir (`thinking` ve `enable_thinking`);
  `agent_decide.py --probe` çıktısındaki `thinking_ok` ayarın işlediğini gösterir.
- **Sıcaklık:** düşünmesi kapalı çağrılar 0, düşünmesi açık bütün çağrılar 0,6 (`THINKING_TEMPERATURE`), testin üçüncü ve
  sonraki turları 1,0 (`THINKING_TEMPERATURE_LATE`) ile gider. Düşünen model düşük sıcaklıkta aynı metni tekrarlayıp
  durabilir; yüksek sıcaklık bunu azaltır, bitirmez. Ekrandaki yeniden başlatma düğmelerinin hepsi (test, verifier, blok, son kontrol
  ve toplu düğmeler) o işi bir üst basamakla sorar, çünkü aynı soru aynı sıcaklıkta yine takılabilir: düşünmesi kapalı çağrı 0,6,
  açık çağrı 1,0. İş bitince sonraki denetimler olağan sıcaklığa döner. Değerler model adına bağlı değildir, `.env` dosyasından değişir ve
  ekrandan başlatılan koşuda da geçerlidir. Değiştirmek kayıtlı sonuçları geçersiz kılmaz. Çağrının sıcaklığı
  `call_times.jsonl` dosyasına yazılır.
- **Kart özeti:** Katman A2'nin en çok 2.000 token'lık özeti analistin sistem promptunun
  sonuna eklenir, kanıt sayılmaz. `ANALYST_CARD_CONTEXT_TOKENS=0` veya `--no-card-context` kapatır.
- **Token kullanımı (`agent/budget.py`):** ajan girdisi bilgi kaybetmeden küçültülür: iki kez
  gönderilen bölümler ve boş alanlar atılır, aynı satırlar "C1-C40" gibi birleştirilir. Bilgi
  çıkaran kısaltma varsayılan olarak kapalıdır, yalnız `AGENT_INPUT_TOKENS` verilirse çalışır.
  Cevap ve düşünme sınırı son kontrol dahil `AGENT_OUTPUT_TOKENS` (100.000), ön analizci için
  `SYNTHESIS_OUTPUT_TOKENS` (64.000). Cevap sınırda kesilirse aynı soru önce sınırın 1,5,
  sonra 2 katıyla yeniden sorulur (`runner.Room`). Model aynı metni tekrarladıysa, modelin
  penceresinde yer yoksa veya sunucu yüksek sınırı reddederse artmaz. Koşu sonunda ajan başına gerçek kullanım yazılır.
- **Eski sonuç:** kayıt, girdi parmak iziyle saklanır. Limit, şema veya önceki test değişirse test
  yeniden analiz edilir. Prompt/model değişikliği kaydı geçersiz kılmaz; `--force` kullanın.
- **Tur 1:** analist ve verifier `thinking=False` (hızlı). Sonuç hemen cache ve
  `results` altına yazılır; major/det bulgu varsa `incomplete=True` işaretlenir.
- **Tur 2 / Tur 3:** `thinking=True`. Deterministik bulgular + verifier issue'ları
  düzeltme talimatına dönüştürülür; analist önceki analizi görerek yeniden yazar,
  verifier tekrar denetler. Varsayılan `max_repairs=2` (toplam 3 tur).
- **Yarıda kesilme:** `incomplete` kayıtlardan kaldığı tur/round devam eder; tur 1
  tekrar edilmez. `--force` (ekranda "Kayıtlı sonuçları yok say, baştan analiz et") cache'i yoksayar; yazılan her
  kayda `forced_at` konur, blok kontrol ve son kontrol bu testleri baştan okur. Yarıda kalırsa kutu işaretlenmeden
  sürdürülür: biten testler, bloklar ve bölümler yinelenmez.
- **Eskalasyon:** Blok Denetleyici veya dış tetikleyici, sonucu `escalate_test` ile
  mevcut round'dan devam ettirir. Onarım turları harcanmış olsa bile Blok Denetleyici için bir
  tur açılır; aynı test en çok 2 kez geri gönderilir, sonrası `needs_review` olarak raporlanır.
  Düzeltme, bulguyu veren blok parçası biter bitmez başlar; uzun süren başka parçaları beklemez. Denetim
  ve düzeltmeler de aynı kanalları paylaşır.

### Birleştirme (merge) işleri

1. **Occurrence birleştirme:** aynı `(step_id, description)` çifti tek occurrence;
   farklı açıklama/sekans `step_id__<hash>` ile ayrı kayıt olur. İç içe sekanslardan
   DFS ile kanonik sıra üretilir; `run_agentic.load_results` sonuçları bu sıraya göre
   dizer; eksik occurrence'lar `context_gates`/`integrity_report` ile raporlanır.
2. **Bağlam birleştirme:** `prior_tests`, `sequence_prior`, `setup_cleanup`,
   `state_actions` ve `preconditions` tek `context_pack` altında toplanır; analist ve
   verifier aynı kanıtı görür.
3. **Sonuç birleştirme:** her test için `condition_card + analysis + deterministic_issues
   + det_false_positives + verifier + tool_evidence + repair_rounds + triggers` tek JSON
   kaydında birleştirilir; cache ve results aynı anda güncellenir.
4. **Blok Denetleyici birleştirme:** aynı test için birden fazla aileden/parçadan gelen
   major bulgular occurrence anahtarıyla gruplanır; `eid`/`finding_ids` ile mevcut
   trigger'larla eşleştirilir; çözülen/eskalasyon bekleyen/ertelenen durumlar bulgu
   bazında işlenir.
5. **Son birleştirme (render):** kart sentezi + tüm test analizleri + deterministik
   bulgular + verifier issue/minor/false-positive listeleri + varsa golden doğrulama
   özeti tek Markdown raporuna yazılır (`agentic.render`).
   Doğrulama sonuçları ayrıca `docs/reviews/agentic_validation_<tarih>.md` raporuna
   birleştirilir.

### Doğrulama / golden (`agent/validate.py`)

`agent/golden/<kart>.json` varsa ilk occurrence sonuçları beklenen cevapla karşılaştırılır:
limit değeri, birim, mod/sınıflandırma, kaynak referansı, Q4 ref kapsamı, Q5 terimleri,
yasak ifadeler, ezber tekrar ve önceki test atıfları puanlanır; test başına ≥%95 başarı
aranır. Golden yoksa (bu şablonda olduğu gibi) doğruluk skoru atlanır.

---

## 4. Tarihsel evreler (özet)

1. **Faz 1 — Prototip:** tek seferlik promptlarla elle denenen analiz.
2. **Faz 2 — Python pipeline (`src_legacy/`):** sabit worker sırası ve kural tabanlı
   bağlam/rapor üretimi; bugün yalnız referans olarak durur, çalıştırılmaz.
3. **Faz 3 — Kalite denetleyicisi:** deterministik doğrulama ve rapor kapıları.
4. **Faz 4 — Agentic pivot:** kanıtı Python, yorumu AI worker üretir; tool-calling,
   verifier ve onarım turları gelir.
5. **Faz 5/6 — Blok Denetleyici (Layer E) ve güvenilirlik:** aile denetimi, occurrence
   modeli, `context_pack`, bulgu-bazlı durum modeli, operatör dili ve rapor birleştirme.

---

## 5. Örnek kart: `90000001` / `DEMO-01`

Amaç: netlist ↔ BOM ↔ analyzedschems ↔ testseq arasındaki bağı küçük ve anlaşılır bir
örnekle göstermek. Devre:

- `FB1` (Murata `BLM18SG121TN1` ferrit boncuk) `/VIN` → `/VIN_FILT`
- `D1` (Vishay `B340LB-E3/52T` Schottky) `/VIN_FILT` → `/VREF_IN`
- `U1` (Analog Devices `ADR421BRZ`, 2.5 V referans) `/VREF_IN` → `/VREF_2V5`
- `C1` (Cal-Chip `GMC04CG220J50NT-LF`, 22 pF) `/VREF_2V5` – `GROUND`
- `U2` (TI `TMP102AIDRLR`, I2C sıcaklık sensörü) `/VREF_2V5` beslemeli

Bloklar: `B01` Giriş Filtre ve Koruma, `B02` 2.5 V Gerilim Referansı, `B03` Sıcaklık
Sensörü. Test akışı `90000001_full.json` içinde 3 alt sekans ve 7 numaralı testtir:

| Test | Sekans | Mod | Özet |
|------|--------|-----|------|
| 1001 | 1000. Açık Devre Testleri | unpowered_resistance | `/VREF_IN` açık devre (100k–1M ohm) |
| 1002 | 1000. Açık Devre Testleri | unpowered_resistance | `/VREF_2V5`–GROUND kısa devre yok (1k–100k ohm) |
| 2001 | 2000. Besleme Gerilim Testleri | voltage | `/VREF_IN` 4.75–5.25 V |
| 2002 | 2000. Besleme Gerilim Testleri | current | `/VIN` 0–30 mA |
| 2003 | 2000. Besleme Gerilim Testleri | voltage | `/VREF_2V5` 2.49–2.51 V |
| 2004 | 2000. Besleme Gerilim Testleri | monitor | `/VREF_2V5` 2.4–2.6 V |
| 3001 | 3000. Sensör Testleri | temp | `U2` sıcaklık 15–45 °C |

Not: Test 2004'ün `nets` alanında komşu testler nedeniyle ek netler görünebilir; bu
`evidence.py` içindeki `measurement_nets` davranışıdır.

---

## 6. Proje yapısı

```
├── plan.md                  # kısa canlı plan / mimari özet
├── README.md                # bu dosya
├── baslat.bat               # arayüzü açar (Windows)
├── version.txt              # main'e alınan son PR ve saati; GitHub'da kendiliğinden güncellenir
├── app/                     # arayüz: yerel sunucu, ekran, demo modeli
├── agent/                   # ajan sistemi
│   ├── agent_decide.py      # .env okuyan tek giriş; API probe/chat
│   ├── runner.py            # tool-calling döngüsü, JSON çıkarımı, loglama
│   ├── agentic.py           # analist + verifier + onarım + synthesize + render
│   ├── evidence.py          # deterministik kanıt çıkarıcı (condition_card)
│   ├── limits.py            # birim ve limit okuma (karttan bağımsız)
│   ├── live.py              # canlı durum olayları ve çağrı süreleri
│   ├── block_controller.py  # Blok Denetleyici (eski Katman E)
│   ├── layer_e.py           # eski isim uyumluluk köprüsü
│   ├── context_gates.py     # occurrence / bağlam kapıları
│   ├── run_agentic.py       # CLI
│   ├── validate.py          # golden karşılaştırma
│   ├── manual.py            # elle düzenleme, özgüne dönme, onay
│   ├── card_info.py         # Karta Özel Bilgiler: mühendisin karta dair yazdıkları
│   ├── net_aliases.json     # test sinyal adı → şema neti eşlemesi
│   ├── golden/              # beklenen cevap dosyaları (bu kopyada boş)
│   ├── prompts/             # sistem promptları
│   └── schemas/             # çıktı JSON şemaları
├── data/
│   ├── analyzedschems/      # 90000001_analyzedschems.json (sentetik DEMO-01)
│   ├── netlists/            # netlist_90000001.json (sentetik DEMO-01)
│   ├── boms/                # 90000001_bom.xlsx (sentetik DEMO-01)
│   ├── testseqs/            # 90000001_full.json (TestStand full export; sentetik)
│   ├── datasheets/          # yalnız DEMO-01'de kullanılan 5 malzemenin datasheet'i
│   ├── datash/              # boş yer tutucu
│   └── draft_analyzedschems/# boş yer tutucu
├── docs/
│   ├── analysis/            # _analiz_core.py (AnCard yükleyici) + README
│   ├── sessions/            # boş (gerçek oturum kayıtları dışarıda)
│   ├── timeline/            # boş
│   ├── reviews/             # boş (koşumda doğrulama raporları yazılır)
│   └── history/             # boş
├── output/                  # çalışma zamanı çıktıları (şu an boş)
├── src_legacy/              # eski Faz 2 pipeline (salt referans)
├── .env.example             # API ayarları şablonu
├── .gitignore
└── requirements.txt
```

---

## 7. Hızlı başlangıç

### KartAI - Test Analiz Asistanı arayüzü

Windows'ta `baslat.bat` dosyasına çift tıklayın (veya `python -X utf8 app/server.py`). Ek kütüphane ve
internet gerekmez; uygulama yalnız bu bilgisayardan açılır.

- **Modeller:** sunucu adresini ve anahtarı bir kez girin, model listesi sunucudan gelir. Ana model,
  blok kontrol ve son kontrol ayrı seçilebilir. "Dene" araç çağrısını ve düşünme ayarını sınar.
- **Yeni analiz:** kartı listeden seçin veya "Yeni kart ekle" ile şematik analiz ve test akışı (`full.json`) dosyalarını
  tek tek seçin; analiz yalnız bu ikisini okur. Dosya adı önemli değildir: içerik denetlenir, kart numarası içerikten
  okunur ve dosyalar `data/` altına uygulamanın beklediği adla kopyalanır. Sonra varsa Karta Özel Bilgiler'i yazın, testleri seçin, başlatın. "Demoyu izle" sahte modelle çalışır,
  çıktısını `output/agent/demo/` altına yazar.
- **Canlı:** aşamalar, paralel kanallar ve altta üç sekme: Testler, Model terminali, Olaylar. Bir kanala
  veya grafikteki bir işe tıklayınca o ajanın yazdığı metin açılır; son biten işlerin metni de okunur. Kanal içindeki iz modelin yazma hızıdır; model susarsa düzleşir. 2 dakika yeni metin gelmezse durum
  "cevap bekleniyor, 3 dk" gibi süreyle yazılır, metin gelince "cevap yazıyor" veya "düşünüyor"a döner; 10 dakikadan sonra "sessiz" yazar.
  Aynı soru yeniden sorulduysa (cevap token sınırında kesildi, süresinde gelmedi veya hata verdi) grafikte o ana beyaz ↻ rozeti konur; rozet her zaman ölçeğinde aynı boydadır,
  yakın olanlar sayısıyla birleşir, üzerine gelince nedeni yazar. Grafik sola sağa sürüklenerek
  (veya ◀ ▶ ile) geçmişe kaydırılır, "Şimdiye dön" canlı izlemeye döner. Pencere kapansa da analiz sürer.
  `baslat.bat` penceresi kapanırsa ekran bağlantının koptuğunu yazar; yeniden açılınca kaldığı yerden sürer.
- **Önceki denetim:** blok kontrol ve son kontrol başlamadan, üstteki kutularında önceki koşudan kalan denetimin durumu yazar:
  "9 kayıtlı, 6 yenilenecek" (üzerine gelince açıklaması çıkar). Kayıtlı bloklar için model çalışmaz. Sayılar o ana kadar bilinenlere göredir;
  düzeltilen veya yeniden başlatılan test, bulunduğu bloğu ya da bölümü yenileneceklere geçirir. İlk koşuda yazı yoktur.
- **Test penceresi:** Testler sekmesinde bir teste basınca açılır. Düğmeler testin durumuna göre değişir:

  | Durum | Düğmeler |
  |---|---|
  | Hatalı, duraksayan | Yeniden başlat, Bilgi ekle |
  | İncele | Yeniden başlat, Bilgi ekle; rapor yazılınca Düzenle ve Onayla |
  | Bilgi eksik (mor ünlem) | Bilgi ekle (mavi), Yeniden başlat. Pencerede neyin eksik olduğu yazar; ör. "Ölçülen hat U5 ile R108 arasındaki hattır" yazılıp yeniden başlatılır. Rapor aktarılamaz, JSON ve Markdown indirilebilir |
  | Onaylı | Bilgi ekle; rapor yazılınca Düzenle. Ana model veya özel bilgi değiştiyse yeni modelle / yeni bilgiyle yeniden başlat |

- **Düzenle:** bölümlerin metni değiştirilir, yapı (`q1`-`q6`) aynı kalır. Kaydedince verifier, blok kontrol ve son
  kontrol yeni metni okur; değiştirmez, itirazı varsa test "incele" olur. Modelin özgün metni saklanır ve geri
  alınabilir. Girdi değişse de düzenleme sorulmadan silinmez.
- **Onayla:** kontrollerin itirazına rağmen testi onaylı sayar; hiçbir model çalışmaz. İtiraz ekranda ve JSON'da durur.
  Test düzenlenir veya yeniden analiz edilirse onay düşer. JSON'da `tests[].manual`: `{"edited": ..., "approved": ...}`
  (zaman) veya `null`; itirazlar `review_reasons` alanındadır, `status` onaylı testte `onayli` olur.
- **Yeniden başlat:** analiz sürerken de çalışır. "Bilgi ekle" ile yazılan teste özel bilgi yeni analizde kullanılır. Test o anda işleniyorsa çalışma kesilir ve baştan
  başlar. Biten testin eski sonucu yenisi tamamlanana kadar durur. Bloğu yeni sonuçla yeniden denetlenir; son kontrol
  sırasında istenirse rapor da yenilenir. Analiz bittikten sonra yalnız o test işlenir.
- **Verifier'ı yeniden başlat:** testin verifier'ı çalışırken test penceresinde çıkar. Süren denetim kesilir; analistin metni, tur
  sayısı ve önceki bulgular korunur, aynı denetim aynı kanalda hemen baştan yapılır. Düğme düşünmeyi açıp kapatmaz.
- **"N testi yeniden başlat":** "incele" veya "hata" durumundaki testlerin hepsini önce sorarak baştan başlatır. Canlı > Testler'de sayımın
  sağında, Sonuçlar'da "Yalnız incelenecekler" kutusunun altındadır. Elle düzenlenen veya onaylanan testler atlanır; sırada olan veya
  o anda işlenen test ikinci kez eklenmez. Böyle test yoksa düğme görünmez, başka bir kartın analizi sürerken kapalıdır.
- **Paralel sayısı:** "Paralel kanallar" başlığının yanındaki − / + düğmeleri, koşu sürerken aynı anda çalışan ajan sayısını 1-10 arasında
  değiştirir. Bir iki saniyede geçerli olur ve sonraki analiz için de saklanır. Azaltınca çalışan işler kesilmez; bitenlerin yerine yenisi başlamaz.
  Analiz bitmiş veya durmuşsa sayı saklanır, sürdürünce ya da yeni analizde geçerli olur. Eski sürümle başlamış analizde değiştirilemez.
- **Blok satırları:** Testler sekmesindeki satırlar koşunun başından itibaren birlikte denetlenen bloklardır (kalabalık
  grubun parçaları grup adının yanında Blok 1, Blok 2 diye alt alta durur), en altta "Son kontrol" satırı durur. Önceki koşuda denetlenen
  blok "denetlendi", yarım kalan "denetlenmedi" yazar; test analizi sürerken başlatılan blok, kendi testleri bitmişse ilk boş kanalda denetlenir. Durumlar: sırada, denetleniyor, duraksadı
  (10 dakika sessizlik), hata aldı, denetlendi. Denetimi biten blok, geri gönderilen testi düzeltilirken ve düzeltme kontrolü beklenirken sarı
  "3 bulgu, 1 test düzeltiliyor" yazar; hepsi kapanınca yeşile döner, düzelmeyen test kalırsa kırmızı "1 test düzelmedi" olur. Blokta "incele" yoktur; bulgu teste yazılır. Sonucu olmayan test bloğa girmez; kendi grubunda
  ayrı bir satırda "sonucu yok, yeniden başlatın" diye durur.
- **Son kontrol satırları:** "Son kontrol"ün altında 20'şer testlik Son Kontrol Blok 1, 2, 3... durur; grafikte ve model terminalinde de aynı adla görünür. Bulgu çıkan testler kendi
  satırında kalır: blok kararını veya analist sırasını bekleyen parlak sarı; aynı test yukarıda yeşil kalır, çünkü blok kontrolden geçmiştir. İşi satırdan çıkan soluklaşır:
  "←" analistte, yeşil "✓" düzeldi, gri "–" vazgeçildi veya sorun öbür testteydi (üstüne gelince nedeni yazar). Düzelmeyen veya
  anlaşılamayan kırmızı "!" olur. Bölüm yeniden okunsa da kalır, test baştan analiz edilince silinir. Bekleyen veya düzeltilen test varken "denetleniyor, 4 dk" yazısı da sarıdır. Koşu durdurulup sürdürülünce
  bu durumlar ve gönderilmemiş bulgular baştan görünür. Olaylar: `final_chunks.chunks` (`issues`, `past`), `final_chunk`, `sent_back`, `final_done`.
- **Son kontrol bulgusunun iki oku:** sarı ok (son kontrolden bloğa) blok kararını ve son kontrolün cevabını bekleyen testleri,
  kırmızı ok (bloktan analiste) onaylanıp düzeltilenleri sayar. İkisi yan yana olduğu için yalnız sayı yazar. Test numaraları blok
  satırlarındadır: sarı kesik çerçeve ve "?" blok kararını bekler, "←" analisttedir. Olaylar: `task.decide`, `task.reply`,
  `final_verdict`, `final_step`. "İncele" olan testin penceresinde tek satır bulgunun kaynağını söyler, altında açık kalan son sorun
  yazar; yazışma "Ayrıntı"dadır (`review_source`, `review_issue`, `final_talk`).
- **Blokta ve son kontrolde Yeniden başlat:** yalnız o denetim yapılır, testler yeniden analiz edilmez. Süren denetim
  kesilir; model hâlâ yazıyorsa önce sorulur. Son kontrolün okuduğu bölümler korunur, yalnız süren ve hata alan bölümler
  okunur. Son kontrol yarıda durduysa satır "6 / 7 blok bitti, yarım kaldı" yazar ve düğmenin adı "Sürdür" olur. Analiz bittikten sonra da çalışır: blok denetlenir, ardından son kontrol ve rapor yenilenir.
- **"N bloğu yeniden başlat":** Canlı > Testler'de "N testi yeniden başlat"ın yanındadır. Hata alan, duraksayan ve denetlenmemiş
  blokların denetimini önce sorarak birlikte baştan başlatır; sorunsuz denetlenen ve normal süren bloklara dokunmaz, testleri yeniden
  analiz etmez. Böyle blok yoksa düğme görünmez.
- **Sonuçlar:** rapor ve test ayrıntıları. Sonuç metninde kartın malzeme adları sarı, hat adları mor yazılır; adlar
  şematik analizden alınır. Teste basınca test penceresindeki düğmeler (Düzenle, Onayla, Yeniden başlat, Bilgi ekle ve
  diğerleri) burada da aynı kurallarla çıkar; son çalıştırılan kart olmasa da kullanılır. Başlatılan denetim bitince rapor
  yerinde yenilenir. Testler gruplu listelenir: grup adına her basış grubu açar veya kapatır ve grup başlığının kendi
  sayfasını gösterir; düğmeleri diğer testlerle aynıdır. Başka bir kartın analizi sürerken düğmeler kapalıdır. "Kart Hata Bulma Asistanına aktar" yalnız bütün testler onaylı,
  blok kontrol ve son kontrol tamamlanmışsa açılır (`handoff` alanı). O uygulama henüz bağlı değildir.
- **Yarıda kalan koşuda Sonuçlar:** motor raporu koşunun sonunda yazar. Koşu sürerken veya durdurulduysa ekran ve indirilen JSON / Markdown,
  hiçbir model çalıştırılmadan kayıtlı sonuçların o anki hâlinden üretilir (`--preview`, `output/agent/guncel/`). Son kontrol
  tamamlanmamışsa ekranda sarı yazar, dosya adı `_son_kontrol_eksik` ile biter; JSON'da `final_control.reviewed` `false` olur,
  `final_control.note` ve `unread_tests` okunmayan testleri söyler. Düzenle ve Onayla yine blok ve son kontrolün okuduğu metinde açılır.
- **Durdur:** biten turlar kayıtlı kalır, yeniden başlatınca kaldığı yerden devam eder.

API anahtarı Windows'ta kullanıcı hesabına şifreli olarak `%APPDATA%\KartAI\TestAnaliz` altında saklanır; repoya,
loga ve çıktı dosyalarına yazılmaz.

Yapı: `app/server.py` yerel sunucu, `app/static/` ekran, `agent/live.py` motorun yazdığı canlı olaylar,
`agent/restarts.py` koşu sürerken gelen yeniden başlatma istekleri.
Analiz ayrı süreçte koşar, olaylar `output/agent/runs/<koşu>/events.jsonl` dosyasından okunur.

### Zaman aşımı

Sınır, modelin hiç veri göndermediği süredir; yazmaya devam eden cevap kesilmez. Akış kapalıysa
(`WORKER_STREAM=0`) cevabın tamamı için geçerlidir.

| Katman | İlk deneme | Zaman aşımında |
|---|---|---|
| Ön analizci, analist, verifier, son kontrol | 15 dk (`WORKER_TIMEOUT`) | 30, 60, 120 dk (`TIMEOUT_GROWTH=2`) |
| Blok Denetleyici | 4 saat (`BLOCK_TIMEOUT`) | aynı süreyle bir kez daha |

Hata alan çağrı 5, 15 ve 60 saniye beklenerek yeniden denenir; bağlantı hatası, 429 ve 5xx süreyi uzatmaz. Bütün
denemeleri API hatasıyla biten test, sırada bekleyen test kalmayınca ilk boş kanalda bir kez daha denenir. Analistin
biten metni verifier'dan önce saklanır (`output/agent/work/<kart>/<test>_taslak.json`); verifier hata alırsa veya koşu
durursa analist aynı metni yeniden yazmaz. Her çağrının süresi
`output/agent/call_times.jsonl` dosyasına (içeriksiz) yazılır; koşu sonunda ajan başına özet basılır.

### Takılma teşhisi

Verifier aynı metni yineleyip takılıyor veya blok kontrol token sınırına çarpıyorsa `app/takilma_teshis.py` dosyasına
çift tıklayın (veya `python -X utf8 app/takilma_teshis.py`). Kayıtları yalnız okur, analiz sürerken de çalışır; döngünün nerede
başladığını, ne yinelendiğini ve blokların token'ı neye harcadığını `output/agent/takilma_teshis.txt` dosyasına yazar.
Tam blok denetimleri, kısa kontrollerden ayrı ve sıcaklığa göre sayılır. Bu özette tanınmayan kelimeler ve sayılar gizlenir. Aynı klasördeki `takilma_ornekleri.txt` kart bilgisi içerir, paylaşmayın.

Aynı çift tıklama son kontrolün analiste döndürdüğü bulguları da sayar (`app/son_kontrol_teshis.py`). `son_kontrol_ozeti.txt`
yalnız sayı ve sabit sözler içerir: bulgu başka bir testi anıyor mu, o test aynı blokta ve aynı koşulda mı, dönen testin bugünkü
durumu ne. `son_kontrol_bulgulari.txt` listeye eşit aralıkla yayılan en çok 10 bulguyu, testlerin limiti ve cihaz durumuyla yazar;
doğru mu yanlış mı olduğuna mühendis karar verir. Bu dosya kart bilgisi içerir, paylaşmayın.

### Blok kontrol denemesi

`blok_denemesi.bat` dosyasına çift tıklayın. En son denetlenen kartın 3 bloğunu, uygulamada seçili modelle, bir bugünkü özetle bir de
tam metinle denetletir. Kayıtlı sonuçlar değişmez, bulgular analiste gitmez. Analiz sürerken başlamaz. Pencere kapanırsa yeniden çift
tıklayınca biten denetimler atlanır, kalanlar çalışır; hepsini baştan yapmak için `python -X utf8 app/blok_denemesi.py --yeniden`.
`output/agent/blok_denemesi_ozeti.txt` paylaşılabilir: token, süre, sınıra çarpma, tekrar ve bulgu sayısı.
`blok_denemesi_bulgulari.txt` bulguların metnidir, kart bilgisi içerir, paylaşmayın.

Tam metni normal analizde açmak için `.env` dosyasına `BLOCK_FULL_TEXT=1` yazılır (varsayılan 0); açılınca bloklar bir kez yeniden
denetlenir.

### Komut satırı

```powershell
pip install -r requirements.txt

# .env.example -> .env kopyala ve API bilgilerini doldur
Copy-Item .env.example .env

# API tool-calling probe
python -X utf8 agent\agent_decide.py --probe

# Kanıt paketini (condition_card) API'siz denetle
python -X utf8 -c "import sys; sys.path.insert(0,'agent'); import evidence, json; print(json.dumps(evidence.condition_card('90000001','2003'), ensure_ascii=False, indent=1)[:2000])"

# Ajan koşumu (API gerekir)
python -X utf8 agent\run_agentic.py --cards 90000001 --tests 2003,2004,3001

# Blok Denetleyici (API gerekir; önce ilgili testlerin sonuçları üretilmiş olmalı)
python -X utf8 agent\block_controller.py --cards 90000001

# Mevcut sonuçlardan yalnız raporu yeniden üret
python -X utf8 agent\run_agentic.py --cards 90000001 --render-only
```

`run_agentic.py` seçenekleri: `--cards`, `--tests`, `--all`, `--all-numbered`,
`--exact-keys`, `--restart`, `--restart-block`, `--restart-final`, `--manual`, `--no-headers`, `--no-info`, `--max-tests`, `--force`, `--no-synth`,
`--no-validate`, `--render-only`, `--no-render`, `--workers`, `--no-card-context`,
`--no-block-controller` (Blok Denetleyici varsayılan açıktır).

### Testler

`pip install pytest` ve `python -m pytest tests`. API gerektirmez; farklı yapıda üç sentetik kart ve
sahte model kullanır. Kodun davranışını sınar, modelin yazdığı metnin kalitesini ölçmez.
Metin kalitesi için `agent/golden/90000001.json` gerçek modelle koşuda otomatik puanlanır.

`output/` altına analiz sonuçları koşum sırasında otomatik yazılır; bu klasörde örnek
çıktı dosyası bilerek bırakılmamıştır.

---

## 8. Notlar

- `numbered.json` kullanılmaz; yalnız `*_full.json` kullanılır.
- **Karta Özel Bilgiler** (Yeni analiz ekranı, isteğe bağlı): şematikte görünmeyen gerçekler serbest metinle
  yazılır (dizilmeyen malzeme, dışarıdan verilen sinyal, yerine lehim, FPGA test kodunun işlevi). Metin ön analiz
  (kart özeti), analist, verifier, blok kontrol ve son kontrole verilir; şematikle çelişirse metin geçerlidir.
  Limit ve birim yine test programından okunur. Test satırındaki not simgesiyle **teste özel bilgi** de yazılır; o
  testi değerlendiren analist, verifier, blok kontrol ve son kontrole gider, değişince yalnız o test yeniden
  analiz edilir. Kart metni değişince kartın kayıtlı analizleri yeniden yapılır; süren
  koşu başladığı metinle biter. `data/card_info/<kart>.json` içinde tutulur ve git'e eklenmez. Eski
  `agent/card_notes.json` varsa, kart için yeni kayıt yapılana kadar okunur.
- `agent/net_aliases.json` test sinyal adı → şema neti eşlemesi tutar.
- `agent/golden/` doğrulama için isteğe bağlı beklenen cevap dosyaları içindir; bu
  kopyada gerçek kart golden'ları yoktur.
- API kimliği yalnız `.env` dosyasından okunur (`agent_decide.py`); `.env.example`
  içinde gerçek anahtar/URL yoktur.
- Bu klasörde `.git` geçmişi yoktur.
