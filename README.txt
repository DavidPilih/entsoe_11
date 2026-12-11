NET-MET Dynamic BSP popravek

Zamenjaj samo:
- Dynamic.py
- investment_optimizer.py

Dynamic režim po popravku:
- odločanje polnjenja: BSP + variabilna omrežnina + obstoječi približek konice,
- odločanje praznjenja: BSP,
- energetski obračun Dynamic scenarija: prevzem in oddaja po intervalni BSP,
- NPV/optimizacija kandidata: uporablja isti BSP energetski obračun,
- drugi scenariji in običajni pogodbeni obračun ostanejo nespremenjeni.

Omejitev: to je bruto BSP scenarij brez agregatorske marže, bilančnih odstopanj,
davkov ali drugih tržnih stroškov, ki v vhodih niso določeni.
