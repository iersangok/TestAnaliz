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

**Durum:** Kodlandı (30 Aralık 2026, `block_controller.split`), 8.11 ile aynı PR'da. `main`'e alma zamanına Ersan
karar verir.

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
turları 1,0 sıcaklıkla gider (`THINKING_TEMPERATURE`, `THINKING_TEMPERATURE_LATE`). Ekrandan
yeniden başlatılan iş, düşünmesi kapalıysa 0,6, açıksa 1,0 kullanır. Bunun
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

### 8.6 Database'e aktarma, asistanı açma ve agentic.md dosyasını Sonuçlar'a ekleme

**Durum:** Planlandı, kodlanmadı. Database'in ne olduğu sonra
kararlaştırılacak (Ersan, 30 Aralık 2026); asistanın nasıl açılacağı da belli değil
(aşağıda "Karar bekleyenler").

**İstenen:** Sonuçlar'daki tek "Kart Hata Bulma Asistanına aktar" düğmesi ikiye ayrılır:

| Yer | Düğme | Ne zaman açık |
|-----|-------|---------------|
| Üstte | Kart Hata Bulma Database'ine Aktar | Yalnız bütün testler analiz edilmiş; hata, "incele" ve hattı bulunamayan test (8.11) kalmamışsa |
| Altta | Kart Hata Bulma Asistanını Aç | Her zaman |

Ayrıca daha önce üretilmiş bir `agentic_<kart>.md` dosyası Sonuçlar'a sonradan eklenebilir;
testler orada görülür ve koşul sağlanıyorsa database'e oradan da aktarılır.

#### Yalnız agentic.md'den analizin başarılı bittiği anlaşılıyor mu?

**Bugün hayır.** 30 Aralık 2026'da demo kartla, sahte modelle denendi: blok kontrolü ve son
kontrolü yapılmamış rapor ile aktarıma hazır raporun `.md` dosyaları birebir aynı çıktı. Bir
testin sonucu silinince `.md` bunu hiç söylemedi.

| Bilgi | `.md` | `.json` |
|-------|-------|---------|
| Analiz edilmiş testin "incele" nedeni | Var ("İnceleme gerekli") | Var |
| Analizi hata alan test | Var ("Analiz alınamadı") | Var |
| Elle düzenleme ve onay | Var | Var |
| Hiç analiz edilmemiş testler | **Yok** | Var (`missing_tests`) |
| Kartta toplam kaç test olması gerektiği | **Yok** | Var (`counts`: analiz edilen + eksik) |
| Blok kontrolü bütün testleri okudu mu | **Yok** | Yalnız sonucu (`handoff`) |
| Son kontrol tamamlandı mı | **Yok** | Var (`final_control.reviewed`) |
| Genel sonuç: aktarılabilir mi | **Yok** | Var (`handoff`) |
| Hangi girdi dosyalarıyla üretildiği | **Yok** | **Yok** |

`.md` içindeki "verifier FAIL" yazısı da ölçü olamaz: elle onaylanan testte durmaya devam eder.
JSON'daki `status: tamam` da tek başına yetmez, çünkü blok kontrolünü kapsamaz; doğru alan
`handoff.ready` alanıdır.

#### 1. adım: agentic.md kendi durumunu taşısın

- Dosyanın başına okunur bir **"Analiz Durumu"** bölümü gelir: "Database'e aktarılabilir" ya da
  "Aktarılamaz" ve nedenleri; toplam, onaylı, incelenecek ve analiz edilmemiş test sayıları;
  analiz edilmemiş testlerin numaraları; elle onaylanan test sayısı; blok ve son kontrolün
  durumu; rapor tarihi.
- Dosyanın sonuna, ekranda görünmeyen bir yorum satırı içinde **raporun JSON verisi**
  (sıkıştırılmış) ve metnin **özeti** (SHA-256) konur. Böylece tek `.md` dosyası yeterlidir ve
  testler metinden tahminle okunmaz.
- JSON'a girdi dosyalarının (`full.json`, `analyzedschems`) SHA-256 değerleri ve rapor kimliği
  eklenir; `schema_version` 1.1 olur.
- Bunun için `final_control.finalize` içinde sıra değişir: önce `handoff` hesaplanır, sonra
  `agentic.render` tamamlanmış raporu alarak `.md` yazar.
- Eski raporlar, analizi yapan bilgisayarda `--render-only` ile yeniden yazılır; model çalışmaz.

#### 2. adım: Sonuçlar'a dosya ekleme

- Kart seçicinin yanına **"Analiz dosyası ekle"** düğmesi gelir; `.md` ve `.json` kabul edilir.
  Dosya adına değil içeriğine bakılır.
- Eklenen rapor `output/agent/imported/` altında ayrı saklanır ve listede "Kart X (dosyadan)"
  diye görünür. Bu bilgisayardaki aynı kartın raporunun üzerine yazılmaz.
- Test listesi, arama, "Yalnız incelenecekler", kart özeti ve test ayrıntıları bugünkü gibi
  çalışır. Bunun için `/api/report` ve `/api/test` eklenen raporu da okur; test ayrıntısı rapordan gelir.
- Eklenen rapor **salt okunurdur**: Düzenle, Onayla ve Yeniden başlat görünmez, çünkü bu işler
  kartın girdi dosyalarını ve ara kayıtlarını ister. "İncele" kalan test analizi yapan
  bilgisayarda çözülür, yeni dosya eklenir. Eklenen rapor listeden kaldırılabilir.

| Eklenen dosya | Ekranda | Database'e aktarma |
|---------------|---------|--------------------|
| Yeni biçim, sorunsuz | Bütün testler | Açık |
| Yeni biçim, eksik veya "incele" var | Bütün testler, nedenler | Kapalı |
| Metni sonradan elle değiştirilmiş (özet tutmuyor) | Özgün veri ve uyarı | Kapalı |
| Eski biçim `.md` (durum bilgisi yok) | Eklenmez; raporun yeniden yazılması istenir | Kapalı |
| Eski biçim `.json` | Bütün testler | Kapalı; raporun yeniden yazılması istenir |
| Bozuk veya başka bir dosya | Eklenmez, nedeni yazılır | Kapalı |

Özet, dosyanın yanlışlıkla değişmesini yakalar; bilerek yapılan sahteciliğe karşı imza değildir.

#### 3. adım: iki düğme

- **Database'ine Aktar** bugünkü `handoff` kuralını kullanır: eksik test yok, "incele" yok, blok
  kontrolü bütün testleri okumuş ve açık bulgusu yok, son kontrol tamam. Kapalıyken nedenleri
  altında yazar.
- Elle onaylanan test bugünkü gibi sorunsuz sayılır; kaç testin elle onaylandığı database'e de yazılır.
- Kural yalnız ekranda değil sunucuda da aranır (`POST /api/transfer`). Bu bilgisayardaki kartta
  rapor aktarımdan hemen önce modelsiz yenilenir, böylece girdisi sonradan değişmiş test
  yakalanır. Kartın analizi sürerken aktarılmaz. Demo sonucu hiç aktarılmaz.
- Eklenen dosyada sayılar ve test durumları yeniden hesaplanır, `handoff` ile çelişirse
  aktarılmaz. Kartın girdi dosyaları bu bilgisayarda da varsa ve SHA-256 değerleri farklıysa uyarılır.
- Düğmenin yanında son aktarım yazar: "30 Aralık 2026 12:40'ta aktarıldı" ya da "Rapor son
  aktarımdan sonra değişti". Aynı rapor ikinci kez kayıt açmaz.
- **Asistanını Aç** rapora bakmaz, veri göndermez, yalnız uygulamayı açar. Adresi
  tanımlı değilse tıklanınca nereden tanımlanacağını söyler.
- Koşu bitince Canlı ekranda çıkan aynı düğme de bu ikiliye döner.

#### 4. adım: database'e yazma

- Yazma tek modülde durur (`app/transfer.py`); hedef değişirse yalnız o modül değişir. Adres ve
  varsa parola uygulama ayarlarında saklanır, parola API anahtarı gibi şifrelenir; repoya girmez.
- Aktarılan kayıt: kart numarası, rapor kimliği ve tarihi, aktarım tarihi, girdi SHA-256
  değerleri, elle onay sayısı, kart özeti ve test başına limit, hatlar, kontrol edilen malzemeler,
  "test kalırsa kontrol sırası", önceki ve sonraki testlerin etkisi.
- Aynı kart yeniden aktarılınca yeni sürüm geçerli olur, eskisi silinmez.
- Kart ya bütünüyle yazılır ya hiç yazılmaz. Hata olursa ekranda "aktarılmadı" ve nedeni yazar.

#### Karar bekleyenler

1. **Database nedir, nereye yazılacak?** Öneri: henüz bir database yoksa ortak bir ağ klasörüne
   kart başına bir JSON dosyası. Sunucu kurulmaz, asistan dosyaları doğrudan okur, sonradan
   gerçek bir veritabanına taşınabilir. Bir database zaten varsa ona yazılır; türü, adresi ve
   tablo yapısı gerekir.
2. **Asistan nasıl açılıyor?** Web adresi mi, bilgisayardaki bir program mı? Öneri: ikisini de
   kabul eden tek bir ayar alanı.

#### Sıra ve kontrol

1. ve 2. adım kararları beklemeden yapılabilir; 3. adımda "Aç" ikinci kararı, 4. adım birincisini
bekler. Otomatik testler en az şunları kapsar: eksik testli, "incele"li, blok veya son kontrolü
yapılmamış raporun `.md` dosyasından bu durumun okunması; dosyadan eklenen raporun JSON ile aynı
çıkması; elle değiştirilmiş, eski ve bozuk dosyalar; koşul sağlanmadan sunucudan
aktarım istenmesi; aynı raporun iki kez aktarılması; yarıda kalan aktarım.

### 8.7 Son kontrol bulgusu önce blok kontrolcüye gider

**Durum:** Kodlandı (`agent/verdicts.py`, `final_control.review`), gerçek modelle denenmedi. `main`'e alınıp alınmayacağına
Ersan karar verecek. `.env` içinde `FINAL_VIA_BLOCK=0` eski akışa (bulgu doğrudan analiste) döndürür. Blok kontrolcünün kabul,
ret ve kanıt yetersiz sayıları raporda (`final_control.verdicts`) ve `son_kontrol_ozeti.txt` dosyasında durur; hiç reddetmiyorsa
adım kaldırılabilir.

**Neden:** Son kontrol metnin tamamını okur ama şemaya bakamaz ve cihaz durumunu ayrı bilgi olarak
almaz. Bulgusu bugün doğrudan analiste "zorunlu düzeltme" olarak gider. Dummy kartın bir koşusunda aynı
hattı 28 V ve 24 V kaynakla ölçen iki doğru test için çelişki yazdı.

#### Akış

1. Son kontrol bulgusunu yazar; analiste bir şey gitmez.
2. Bulgu iki testi anıyorsa ve testler ayrı bloklardaysa **her test kendi blok kontrolcüsüne** gider. İkisi de
   iki testin tam metnini, limitini, ölçüm türünü, cihaz durumunu ve şema araçlarını görür, ama yalnız kendi
   testi için karar yazar. Testler aynı bloktaysa tek istek yeter. Bir bloğun bulguları birlikte sorulur.
3. **Yanlış:** O test analiste gider. Bulguyu **hem analist hem verifier** görür.
4. **Doğru** ya da **kanıt yetmiyor:** Gerekçesi son kontrole döner. Son kontrol vazgeçer ya da yeni kanıtla bir
   kez daha sorar. İki testten biri yanlış bulunduysa bulgu onun düzeltmesiyle kapanır, öbürü için geri dönülmez.
5. İkinci turda da sonuç çıkmazsa metin değişmez, test kırmızı "incele" olur, kararı kullanıcı verir.
   Son kontrol ilk cevaptan sonra vazgeçerse test onaylı kalır.

#### Hangi test düzeltilecek?

Blok kontrolcü testi öbürüne göre değil, kendi limitine, cihaz durumuna ve şemaya göre değerlendirir. Her test
için ayrı karar çıkar: doğru, yanlış veya kanıt yetmiyor.

| Durum | Sonuç |
|-------|-------|
| Suçlanan test yanlış | O düzeltilir |
| Aslında öbür test yanlış | Öbürü düzeltilir |
| İkisi de yanlış | İkisi de düzeltilir |
| İkisi de doğru, koşullar farklı | Hiçbiri değişmez, bulgu reddedilir |
| Kanıt yetmiyor | Gerekçeyle son kontrole döner; ikinci soruda da yetmezse metin değişmez, o test "incele" olur |

Kararı kod da denetler: "yanlış" için gösterilen cümle metinde yoksa veya testin kendi limitiyse karar
geçersizdir; cihaz durumu "belirsiz" ise ona dayanarak "yanlış" denemez; karar yazılmamış test yeniden
sorulur. Bu kural yalnız mantık olarak denendi, gerçek modelle denenmedi.

#### Düzeltme ve döngünün bitmesi

- Yeni metin verifier'dan geçmezse test normal akıştaki gibi yeniden analiste gider. Tur sınırı biterse
  "incele" olur.
- Verifier'dan geçen metinde blok kontrolcü bulgunun giderilip giderilmediğine kısaca bakar.
- Bir bulgu en çok iki kez sorulur. Son kontrol bir testi en çok bir kez, blok kontrolcü en çok iki kez
  analiste döndürür. Sınır dolunca yeni bulgu yalnız "incele" yazar.
- "İncele" olan test kendiliğinden yeniden denenmez. Kullanıcı düzenler veya yeniden başlatırsa verifier,
  bloğu ve son kontrol bölümü yeniden okur. Elle yazılan metni ajanlar değiştirmez, yalnız itiraz yazar.
  Yeniden başlatma geri gönderme sayacını sıfırlar.
- Blok kontrolcü hata alır veya token sınırına takılırsa koşu durmaz. Karara bağlanamayan testin metni
  değişmez, test "incele" olur ve denetim ekrandan yeniden başlatılabilir.

#### "İncele"de bulgunun kaynağı

Test penceresinde tek kısa satır bulgunun nereden gelip nerede kaldığını söyler; altında yalnız **açık kalan son
sorun** yazar. Önceki yazışma "Ayrıntı" açılınca görünür. Tek verifier ve blok bulguları da kaynağını gösterir.

| Ne oldu | Satır |
|---------|-------|
| Testin kendi turları bitti | Verifier buldu, düzeltme verifier'dan geçemedi |
| Blok bulgusu düzeltilemedi | Blok kontrolcü buldu, düzeltme verifier'dan geçemedi |
| Son kontrol bulgusu düzeltilemedi | Son kontrol buldu, blok kontrolcü onayladı, düzeltme verifier'dan geçemedi |
| İki kez reddedildi | Son kontrol buldu, blok kontrolcü iki kez reddetti |
| Kanıt yetmedi | Son kontrol buldu, blok kontrolcü kanıtı yetersiz gördü |
| Blok karar veremedi | Son kontrol buldu, blok kontrolcü cevabı tamamlayamadı |

### 8.8 Blok kontrolcü normal denetimde tam metni görür

**Durum:** Seçenek ve deneme aracı yazıldı, varsayılan kapalı (`BLOCK_FULL_TEXT=0`). Açık kalıp kalmayacağına
`blok_denemesi.bat` sonucuna göre karar verilecek; gerçek modelle henüz denenmedi.

**Bugün:** v2'deki gibi özet görür: açıklama, ölçülen yer ve amaç gitmez, arıza kontrol sırasının ilk 2 adımı
en çok 120'şer karakterle gider, testin kendi limiti yoktur. En çok 3 önemli bulgu yazar.

**Yapılacak:**

- Her testin tam metni ve limiti verilir. "En çok 3 önemli bulgu" sınırı kalkar; yalnız emin olduğu bulguyu
  yazma kuralı kalır.
- Deneme aynı 3 bloğu iki hâliyle de çalıştırır; doğru bulgu sayısı, süre ve sınıra çarpma karşılaştırılır.
  Sınır tekrardan doluyorsa sınırı büyütmek veya bloğu küçültmek çözmez, döngü ayrıca ele alınır.
- Dummy kartta ölçülen test boyuyla 15 testlik bloğun test bilgileri 14 binden 33 bin token'a çıkar.
- Sınıra daha sık çarparsa blok 15 yerine en çok 10 teste iner. Bu, 8.2'deki eşit bölme ile birlikte yapılır:
  ikisi de eski blok denetimlerini bir kez yeniletir.
- Sınıra yine takılan blok koşuyu durdurmaz; denetlenmemiş testleri "incele" olur. Bugün yalnız blok hatalı
  görünür ve rapor aktarılamaz, testler yeşil kalır.

**Sıra:** Önce kayıtlardaki son kontrol bulguları sayılır (`app/son_kontrol_teshis.py`), sonra 8.7, sonra 8.8, sonra 8.10.
Ayrı yapılır ki hangisinin işe yaradığı görülsün.

### 8.9 Bir istekte girdi ve cevap toplamı en çok 250 bin token

**Durum:** Kararlaştırıldı (30 Aralık 2026), kodlanmadı.

**Bugün:** Uygulama model penceresini sunucudan okur (`agent_decide.context_window`), sunucu bildirmezse
bilmez; elle yazılacak bir ayar yoktur. Pencere yalnız kesilen cevabın sınırı artarken hesaba katılır, ilk
istekte katılmaz. Sınır ilk değerin en çok 2 katına çıkar: 100, 150, 200 bin.

**Yapılacak:**

- Tek bir "istek başına toplam token" ayarı eklenir, varsayılanı **250 bin**. 512 bin pencereli modele de
  256 bin pencereli modele de sığar. Sunucu daha küçük pencere bildirirse o geçerlidir.
- Cevap ve düşünme sınırı 100, 150, 200 bin, sonra toplamda kalan yer kadar olur.
- Her istekte, ilk istek dahil: `sınır = en küçüğü(istenen sınır, toplam - girdi)`. Girdi sayısı tahminse
  küçük bir pay bırakılır.
- Model aynı metni yineliyorsa sınır bugünkü gibi artmaz.

| Girdi | En yüksek cevap |
|-------|-----------------|
| 10 bin | 240 bin |
| 33 bin | 217 bin |
| 60 bin | 190 bin |

### 8.10 Son kontrol 30 testlik, örtüşen bölümler okur

**Durum:** 30 test ve 10 test örtüşme kararlaştırıldı (30 Aralık 2026), kodlanmadı. 8.8'den sonra yapılır.

**Bugün:** Testler yürütme sırasıyla 20'şer bölünür; konuya veya hatta göre gruplanmaz. İki test ancak aynı
bölüme düşerse karşılaştırılır.

**Yapılacak:** Bölüm 30 test olur, ardışık bölümler 10 test örtüşür: 1-30, 21-50, 41-70. İki sayı da ayardan
değişir. Aynı test için iki bölümden gelen bulgular blok kontrolcüye birlikte gider ve bir kez sayılır. Örtüşen
yerdeki bir test değişirse onu okuyan iki bölüm de yeniden okunur. Bulgular bugün bölüm biter bitmez analiste gider;
örtüşen test ise onu okuyan iki bölümün de bitmesini bekler.

Ölçüm dummy kart 90000002'nin eski bir koşusundaki metinlerle yapıldı (47 test, test başına yaklaşık 1.400 token):

| 140 testlik kart | 20'şer, bugün | 30'ar, 10 örtüşen |
|------------------|---------------|-------------------|
| İstek sayısı | 7 | 7 |
| Bir isteğin girdisi | 28-30 bin | 43-45 bin |
| 250 bin toplamda cevaba kalan | 220 bin | 205 bin |
| Birlikte okunan test çiftleri | %14 | %26 |

**Kısaltılmış metin yeter mi?** Dil düzeltmesi için hayır: düzeltme metinden birebir alıntıyla yapılır, bu yüzden
açıklama, ölçülen yer, amaç, arıza kontrol sırası ve önceki/sonraki test alanlarının tamamı gerekir. Çelişki
bulmak için limit, ölçüm türü, hatlar, besleme ve yazılım durumu, açıklama, ölçülen yer ve amaç yeter. En uzun
alan olan arıza kontrol sırası (girdinin üçte biri) çıkabilir, çünkü onu 8.8'den sonra blok kontrolcü tam okur.
Besleme ve yazılım durumu bugün son kontrole gitmiyor; eklenmeli, yanlış çelişkilerin bilinen nedeni budur.

**Bölümler arası karşılaştırmanın yerini tutar mı?** Kısmen. 10 testten yakın çiftler hep birlikte okunur, 30
testten uzak olanlar hiç okunmaz. Dummy kartta aynı hattı ölçen 24 çiftin 17'si birbirine en çok 10 test
uzaklıkta, 7'si daha uzakta (en çok 45). Kalan boşluk için kısa alanlarla **bütün kart tek istekte** okunabilir:
test başına yaklaşık 750 token, 140 test için yaklaşık 105 bin girdi. Gerekli olup olmadığına, son kontrol
bulguları sayıldıktan ve 30'luk bölüm denendikten sonra karar verilir. Uzun girdide modelin dikkati de
dağılabilir; bu yalnız gerçek modelle görülür.

**Düşünme kapalı son kontrol:** Denenecek seçenektir; bugün son kontrol düşünerek okur. Blok kontrolcü tam metni
okumaya başlayınca son kontrole daha hafif bir iş kalır. Aynı bölümler düşünme açık ve kapalı okunur; doğru bulgu
sayısı, yanlış alarm, süre ve takılma karşılaştırılır. Kapalı hâli takılmayı ve süreyi azaltabilir ama uzak
testler arasındaki çelişkiyi kaçırabilir. Açık mı kapalı mı kalacağına bu sonuçla karar verilir.

### 8.11 Ölçülen hat, kısa devre niyeti ve hattan beslenen malzemeler

**Durum:** Kodlandı (30 Aralık 2026), 8.2 ile aynı PR'da. `main`'e alma zamanına Ersan karar verir. Gerçek modelle
henüz denenmedi (aşağıda 4. adım). Aşağıdaki "Bugün" bölümleri değişiklikten önceki hâli anlatır.

**Genişletme (Ersan, 31 Aralık 2026), aynı PR'da kodlandı:** Mor işaretin adı "bilgi eksik" oldu ve hat ile malzemeyi kapsar; yalnız
analiz gerçekten yapılamıyorsa çıkar. Şematik analizde olmayan malzemeyi ve kendi adımında olmayan limiti analist akıl yürüterek bulur.
Verifier dayanaklı varsayımı geri çevirmez. En yakın üst başlık (202100 için 202000), hat ve malzeme çıkmadıysa daha üsttekiler ve testten hemen önceki numarasız
adımlar (limiti yoksa onların limitleri de) kanıta girer; analist bütün test programında arama yapabilir. Limit yokluğu mor olmaz. Analiz yapıldıysa test onaylı kalır, açık soru varsa yanında küçük
"?" görünür. Aşağıdaki "tahmin etmez" ifadeleri, dayanaksız tahmin anlamındadır.

**Ölçülen yenileme:** Eski sürümle biten bir kart yeni sürümle açılınca dummy 90000002'de 47 testin 30'u, 90000001'de
10 testin 6'sı yeniden analiz edilir (grup başlıkları dahil).

**Neden birlikte ve koşu arasında:** Dördü de ajana giden kanıtı değiştirir. Kanıtı değişen testin kayıtlı analizi
eskir ve yeniden yapılır. Yalnız D'deki malzeme listesinin dolması bile dummy 90000002'de 38 testin 22'sini,
90000001'de 7 testin 6'sını etkiler. Ayrı ayrı alınırsa aynı testler birkaç kez yeniden analiz edilir.

#### A. Hat bulunamazsa analist arar, o da bulamazsa kullanıcıya sorar

**Bugün:** Ölçülen hat yalnız test ve sekans adında aranır (`evidence.infer_nets`). Bulunamazsa ajana söylenmez;
malzeme, akım yolu ve ölçüm noktası kontrolleri de atlanır. Dummy 90000002'de 38 testin 7'si böyle: altı LED testi
ve 5003 sıcaklık testi. Malzeme listesi ve arıza sırası boş bir LED analizi kural kontrolünden bulgusuz geçiyor.

**Akış:**

1. Kod hattı test ve sekans adında arar. Bulamazsa kanıta "ölçülen hat bulunamadı" ve varsa adayları yazar.
2. Analist, teste özel bilgiye, test adına ve şemaya bakarak hattı arar. Açık eşleşmeyi kendisi kurar, kullanıcıya
   sormaz: test "3V3 Güç Testi", hat `/PWR_3V3` ise eşleşme açıktır. Varsayımı analizde yazar: "Testteki 3V3'ün
   /PWR_3V3 hattı olduğu varsayıldı."
3. Birden çok hat aynı derecede uyuyorsa (iki kanal gibi) veya hiçbiri uymuyorsa tahmin etmez. "Ölçülen hat
   bulunamadığı için analiz yapılamadı" bulgusunu, nereye baktığını ve ne bilgi gerektiğini yazar.
4. Kullanıcı teste basınca eksik bilgiyi görür ve serbest metin yazar: "Ölçülen hat U5 ile R108 arasındaki hattır."
   Yalnız o test yeniden analiz edilir. Koşu bu sırada beklemez.

Ayrı bir "hatları gir" ekranı yapılmaz ve hat listeden seçtirilmez: şemada adı olmayan hatlar `$N65...` gibi
adlarla geliyor, kullanıcı bunları tanıyamaz.

**Hat gerekmeyen test:** Test adında malzeme (5003'te U9) veya şemada tek karşılığı olan LED (`PWR_LED`, D3) varsa
analiz onunla yapılır. Hat bulunamadı bulgusu yalnız neyin ölçüldüğü hiç anlaşılamıyorsa yazılır; grup başlığı ve
yazılım yükleme gibi ölçüm yapmayan adımlarda yazılmaz.

**Kodda eksik olanlar:**

- **Ad eşleşmesi tek yönlü.** Testte `PWR_3V3`, şemada `/3V3` ise bulunuyor; testte `3V3`, şemada `/PWR_3V3` ise
  bulunmuyor (denendi). Tek uyan hat varsa kod ters yönü de bulsun.
- **Analistin arama aracı yetersiz.** `get_net` kısa adları (`5V`) aramıyor, benzer hatlardan ilkini aday olduğunu
  söylemeden seçebiliyor ve hatların listesini veren araç yok. Hat adı, malzeme adı ve görev açıklamasında arayan,
  bütün adayları döndüren bir arama eklenir. Bu, bulgu listesindeki 17 numarayı (benzer hat adı) da kapatır.
- Analistin bulduğu hat ayrı bir alanda döner; şemada varsa kural kontrolleri o hatla çalışır. Bugün yalnız kodun
  bulduğu hatla çalışıyorlar.

**Verifier ile boşuna tur dönmesin:** "Hat bulunamadı" cevabı ayrı bir sonuç türüdür. İlk turda düşünme kapalı
olduğu için analist bir kez de düşünme açık arar. Yine bulamazsa sonuç kesinleşir: verifier çağrılmaz, düzeltme turu
açılmaz, malzeme listesi boş diye geri gönderilmez. Blok ve son kontrol bu testi eksik veya çelişkili saymaz.
Analist hattı varsayımla bulduysa verifier normal çalışır ve yalnız varsayımın makul olup olmadığına bakar; yazılmış
bir varsayımı uydurma saymaz. Hattı bulunan testte malzeme listesi ve arıza sırası boş bırakılamaz.

**Ekran:**

- Test kırmızıdan ayrı, **mor ünlemle** görünür; Canlı'da ve Sonuçlar'da aynıdır. "Onayla" düğmesi çıkmaz, çünkü
  onaylanacak analiz yoktur.
- Test penceresinde neyin eksik olduğu yazar ve **"Bilgi ekle" düğmesi mavi** olur. Bilgi yazılınca mavi, bugün de
  olan "Yeni bilgiyle yeniden başlat" düğmesine geçer.

**Koşu, aktarma ve JSON** (karar: Ersan, 30 Aralık 2026):

- Mor test koşuyu durdurmaz. Blok kontrol ve son kontrol öbür testleri normal denetler, koşu sonuna kadar gider.
- **Hata bulma database'ine aktarma mor test kaldıkça bekler** (8.6). Kapalı düğmenin altında "2 testin ölçülen hattı
  bulunamadı, bilgi girin" gibi ayrı bir neden yazar.
- **JSON çıktısı kullanıcı isterse her zaman alınabilir.** Bugün de böyle: Sonuçlar'daki "JSON indir", eksik veya
  "incele" kalan test varken de açık, aktarma koşuluna bakmıyor; koşu yarıda durmuşsa da o ana kadarki sonucu
  veriyor. Bu davranış korunur ve testle sabitlenir.
- JSON'da mor testin durumu "analiz edilemedi" olur; nedeni, bakılan yerler ve istenen bilgi yazar. Dosyanın genel
  durumu "tamam" olmaz, `handoff.ready` kapalı kalır ve mor test sayısı ayrıca yazar. Böylece dosyayı okuyan program
  eksik analizi tamam sanmaz. Markdown raporda da aynı not yazar.

**Var olan bilgi girişi yeter mi?** Evet, yeni giriş gerekmez. "Bilgi ekle" kutusu, serbest metin, metnin analiste ve
verifier'a gitmesi, koşu sürerken yalnız o testi yeniden başlatma ve öbür testlerin eskimemesi bugün var. Metindeki
malzemeler tanınır ve bacaklarının hatları ajana verilir. İki eksik var:

- "U5 ile R108 arasındaki hat" yazılınca iki malzemenin bütün hatları birlikte ilgili sayılıyor. Kod ikisinin
  **ortak hattını** da bulup kanıta yazar; böylece `$N65...` adını kimsenin bilmesi gerekmez. Ortak hat birden
  çoksa hepsi yazılır, toprak yalnız başka ortak hat yoksa verilir.
- "Bilgi ekle" düğmesinin mavi hâli ve mor durum yok, eklenecek.

#### B. Aynı adlı testin hattı kesin bilgi sayılmasın

**Bugün:** Hattı bulunamayan test, kartta açıklaması aynı olan ilk testin hattını alır (`evidence.condition_card`).
Test numarasına, kanala ve limite bakılmaz, kanıtta kopya olduğu yazmaz. İki kanalda da "Çıkış Gerilim Testi" varsa
ikinci kanal birincinin hattıyla analiz edilir.

**Yapılacak:**

- Kopyalanan hat ölçülen hatların arasına girmez; ayrı bir aday alanında "1005 numaralı testten alındı,
  doğrulanmadı" bilgisiyle verilir. Hiç bilgi vermemekten iyidir.
- Aynı adlı testler farklı hatlar gösteriyorsa hepsi aday olur. Kanalı veya limiti farklı olan aday, bu farkla yazılır.
- Kural kontrolleri adayı ölçülen hat saymaz. Analiz adayı kullanırsa bunun doğrulanmadığını yazar; verifier adayı
  kesin bilgi gibi yazan analizi geri gönderir.
- Analist adayı destekleyen bir şey bulamazsa A'daki "hat bulunamadı" sonucunu yazar ve adayı da kullanıcıya gösterir.

#### C. Kısa devre testinin niyeti limitten okunsun

**Bugün:** `evidence.intent_of` niyeti addan ve sabit ohm sınırlarından seçer: alt sınır 100 ohm ve üstüyse, ya da
0'dan büyükken üst sınır 1000 ohm ve üstüyse veya yoksa "istenmeyen kısa devre yok" der.

| Test | Bugünkü niyet | Doğrusu |
|------|---------------|---------|
| 0-5, 1-200, en çok 1000 ohm | süreklilik | süreklilik |
| 1-1000 ohm | istenmeyen kısa devre yok | süreklilik olabilir |
| 5004 kısa devre akımı, 20-250 mA | süreklilik | akım ölçümü |
| "Açık devre" adlı, 0-5 ohm | açık devre beklenir | ad ile limit çelişiyor |
| 1V0-GND, 20-10000 ohm (dummy 1004) | istenmeyen kısa devre yok | istenmeyen kısa devre yok |

**Yapılacak:** Sabit ohm sınırı kalkar, niyeti ajan çıkarır. Bütün ajanlara (analist, verifier, blok, son kontrol)
aynı kısa ön bilgi gider:

- Bu kartlarda "kısa devre testi" genelde hattın sürekliliğini kontrol eder: olması gereken bağlantı var mı?
  Üst sınır sabit değildir; 5, 200 veya 1000 ohm olabilir.
- Limit yalnız üst sınır koyuyorsa veya alt sınır 0 ise düşük direnç geçer: süreklilik.
- Yüksek alt sınır varsa düşük direnç kalır: istenmeyen kısa devre aranıyor.
- **Alt sınır küçük ama 0 değilse limit tek başına yetmez** (1-1000 ile 20-10000 ohm birbirine benzer). O zaman
  ölçülen iki uca bakılır: besleme hattı ile toprak arasında süreklilik istenmez; aynı hattın iki ucu arasında istenir.
- Hâlâ belli değilse ajan bunu açık soru yazar. Ad ile limit çelişirse limit geçerlidir ve çelişki yazılır.
- Birim ohm değilse (akım, gerilim) süreklilik denmez. Röle ile kurulan yol için bugünkü ayrı niyet kalır.

**Değişecek yerler:** `intent_of`; analist talimatında 2c, verifier talimatında 3b (bugün ters yorumu önemli hata
sayıyor, yanlış niyette doğru analizi geri çevirir); blok ve son kontrole giden `intent` alanı. Python kural
kontrollerinin hiçbiri niyeti kullanmıyor, orada değişiklik gerekmez.

#### D. Hattan beslenen malzemelerin listesi boş geliyor

**Bugün:** `evidence.power_context` listeyi keserken hata alıyor, hata yutuluyor ve liste her hatta boş gidiyor.
Ajan bunu "bu hattan beslenen yok" diye okuyabilir. Etkisi kısmen sınırlı: aynı malzemeler hattın üye listesinde var.

**Yapılacak:**

- Kesme düzelir, hata yutulmaz. Liste gerçekten kesilirse kaç malzemenin yazılmadığı belirtilir.
- **Yalnız hatayı düzeltmek yetmez:** Bağlı hattın malzemeleri de aynı listeye giriyor: /3V3_RF'ten yalnız U10
  beslenirken listede /3V3'ün altı malzemesi de var. Her malzeme beslendiği hatla yazılır.
- Hattı üreten regülatör listeye girmemeli. Dummy kartta girmiyor; başka kartlar için kontrol ve test eklenir.
- **Dil:** Sabit bir terim yok. "Hattan beslenen elemanlar", "akım çeken malzemeler", "3V3 kullanan entegreler" gibi
  doğal anlatım serbesttir. "Yük" yasak değildir, yalnız tecrübesiz personel hatta bağlı direnç veya yük modülü
  sanabileceği için tercih edilmez. Talimata bu tek cümle eklenir; kural kontrolü eklenmez, verifier bunun için
  bulgu yazmaz.
- Rapordaki "Güç Rayları" satırında "yükler" yerine "beslenen malzemeler" yazar (`agentic.render`).

#### Sıra ve kontrol

1. D, sonra A ve B, sonra C kodlanır; 8.2 ile aynı PR'da, süren koşu bitince alınır.
2. Modelsiz kontrol: dummy kartlarda hattı bulunamayan test sayısı, hattın kaynağı ve her hattın beslenen listesi
   eski ve yeni kodla karşılaştırılır. Beklenen: yedi testin ölçtüğü hat veya malzeme bulunur, C tablosu doğru çıkar.
3. Testler: iki kanalda aynı adlı test, 1-1000 ohm süreklilik, 20-10000 ohm besleme-toprak, mA birimli kısa devre,
   hattı üreten regülatörün listede olmaması; "3V3 Güç Testi" ile `/PWR_3V3`; iki eşit aday; hattı bulunamayan testte
   verifier'ın çağrılmaması ve turun açılmaması; mor test varken aktarmanın kapalı, JSON indirmenin açık olması; "U5 ile R108 arası" metninden ortak hat; bilgi yazılınca yalnız o
   testin yenilenmesi.
4. Gerçek modelle önce birkaç kısa devre, LED ve adı şemayla tutmayan test denenir, sonra kart koşulur. Kayıtlı analizler talimat
   değişince eskimez; yalnız kanıtı değişen testler yenilenir. Kısa devre testlerinin yenilendiği ayrıca kontrol edilir.
