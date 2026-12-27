# data/ — sentetik örnek veri

Bu klasörde gerçek kart verisi yoktur. Tüm kart verileri `DEMO-01` (`90000001`)
sentetik kartı için üretilmiştir:

| Klasör | İçerik |
|--------|--------|
| `analyzedschems/90000001_analyzedschems.json` | Blok, malzeme, pin-net, verified_rails, test_knowledge |
| `boms/90000001_bom.xlsx` | 5 malzemelik BOM (Sheet1; sütunlar orijinal yapıyla aynı) |
| `netlists/netlist_90000001.json` | board/components/nets/integrity yapısı |
| `testseqs/90000001_full.json` | TestStand full export (7 numaralı test, 3 alt sekans) |
| `datasheets/` | **Yalnız** DEMO-01'de kullanılan 5 gerçek malzemenin public datasheet JSON'ları |
| `datash/` | Boş yer tutucu (kullanılmıyor) |
| `draft_analyzedschems/` | Boş yer tutucu (taslak şemalar için) |

`datasheets/` içeriği (used parts only):

- `MURATA_BLM18SG121TN1.json` → FB1
- `VISHAY_B340LB-E3-52T.json` → D1
- `ANALOG_DEVICES_(LINEAR_TECH)_ADR421BRZ.json` → U1
- `CAL-CHIP_GMC04CG220J50NT-LF;EK-ADD-SEE_PAGE_A-3.json` → C1
- `TEXAS_INSTRUMENTS_TMP102AIDRLR.json` → U2

`90000002` (`DEMO-02`) uzun akışı sınamak için üretilmiş yapay karttır: güç kaynağı, röle, sinyal
üreteci, elektronik yük, DIO, elle switch ve FPGA yazılım yükleme/silme adımları içerir. Kart, akış
ve beklenen cevaplar `python tools/uret_demo02.py` ile üretilir; dosyaları elle değiştirmeyin.
`agent/golden/90000002_durum.json` her test anındaki doğru kart durumudur.
