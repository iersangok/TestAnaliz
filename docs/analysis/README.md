# docs/analysis/

Bu klasörde gerçek kart defterleri/analiz çıktıları bulunmaz.

- `_analiz_core.py`: `agent/evidence.py` tarafından kullanılan `AnCard` yükleyicisi.
  Yalnız `data/analyzedschems/<kart>_analyzedschems.json` ve
  `data/testseqs/<kart>_full.json` dosyalarını okur.
- Analiz çıktıları koşum sırasında `output/agent/` altına yazılır; istenirse
  `agentic.render` ile bu klasör altında kart klasörü oluşturulabilir.
