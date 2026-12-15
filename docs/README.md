# Documentation pas à pas

Ces guides racontent le projet dans l'ordre où il a été construit, avec la théorie utile à chaque étape.
Ils complètent le [README principal](../README.md), qui donne les résultats.

```mermaid
flowchart LR
    A["1. Architecture<br/>et pont eNSP ↔ VM"] --> B["2. SNMP, syslog<br/>et Zabbix"]
    B --> C["3. Pannes<br/>provoquées"]
    C --> D["4. Détection<br/>et corrélation"]
    D --> E["5. Captures<br/>et dépannage"]
```

| Guide | Ce qu'on y apprend |
| --- | --- |
| [01 · Architecture et pont eNSP ↔ VM](01-architecture-et-pont.md) | Plan d'adressage, loopbacks de supervision, pourquoi le Cloud eNSP échoue en Host-Only et comment le tunnel UDP le remplace |
| [02 · SNMP, syslog et Zabbix](02-snmp-syslog-zabbix.md) | MIB, OID, compteurs 64 bits, calcul d'un débit, polling contre traps, sévérités syslog, modèles, découverte et déclencheurs Zabbix |
| [03 · Pannes provoquées](03-pannes-provoquees.md) | Convergence OSPF, les 4 scénarios, vérité terrain, déroulé de la campagne du 14 décembre 2026 |
| [04 · Détection et corrélation](04-detection-et-correlation.md) | Fenêtres d'une minute, score z, IsolationForest, échantillonnage, métriques d'évaluation, regroupement par union-find, relecture critique des résultats |
| [05 · Captures et dépannage](05-captures-et-depannage.md) | Comment chaque capture a été obtenue, journal des problèmes rencontrés et de leur solution |
