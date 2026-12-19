# Sobre esta carpeta

## Contenido
Documentos que forman la base de conocimiento (RAG) del centro de control. La
carpeta combina dos tipos de documentos:

- **Documentos de ejemplo (01 a 03)**, redactados para este proyecto académico.
  Los procedimientos internos de un centro de control de Adif no son públicos,
  así que estos ficheros los simulan. Sus umbrales (5, 15 y 30 minutos) se basan
  en los criterios oficiales del documento 05. No son normativa oficial de Adif
  ni de Renfe y no deben usarse para operar una red real.
- **Normativa y fuentes oficiales (04 a 06)**, con extractos de textos públicos:
  - 04: Reglamento (UE) 2021/782, derechos de los viajeros ante retrasos.
  - 05: cómo se mide la puntualidad (Reglamento de Ejecución (UE) 2015/1100,
    CNMC y compromiso de puntualidad de Renfe).
  - 06: Reglamento de Circulación Ferroviaria (Real Decreto 664/2015),
    definiciones y reglas generales.
  Son resúmenes con citas literales breves y el enlace al texto oficial. Ante
  cualquier duda manda el texto publicado en el BOE o en el Diario Oficial de la UE.

## Cómo ampliarla
Añade aquí ficheros Markdown (.md) con más documentación pública, citando la
fuente al principio, y vuelve a construir el índice con `python -m ccf.rag.index`.
