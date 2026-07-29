"""ML de anomalia em streaming (complementar, nunca decide sozinho).

Wrapper sobre `river.anomaly.HalfSpaceTrees`: one-class, treina só com dados
normais (anomalias são raras), inferência barata, API incremental que casa com o
loop de eventos. Produz um score contínuo em [0, 1] que reforça as regras.

Degrada graciosamente: se o `river` não estiver instalado, `available` fica
False e o score é sempre 0.0 — o resto do sistema segue com NEWS2 + estatística.
"""

from __future__ import annotations

try:  # pragma: no cover - depende de dependência opcional
    from river import anomaly, preprocessing, compose

    _RIVER_OK = True
except Exception:  # pragma: no cover
    _RIVER_OK = False


class StreamingAnomalyModel:
    """HalfSpaceTrees online sobre o vetor multivariado de sinais vitais."""

    FEATURES = ("hr", "spo2", "sbp", "resp_rate")

    def __init__(self, n_trees: int = 25, height: int = 15, window_size: int = 60, seed: int = 42) -> None:
        self.available = _RIVER_OK
        self._n_seen = 0
        self.warmup = window_size
        if _RIVER_OK:
            # Normalização online + HalfSpaceTrees. HST espera features em [0, 1];
            # o MinMaxScaler online cuida disso.
            self._model = compose.Pipeline(
                preprocessing.MinMaxScaler(),
                anomaly.HalfSpaceTrees(
                    n_trees=n_trees, height=height, window_size=window_size, seed=seed
                ),
            )
        else:
            self._model = None

    def _features(self, sample) -> dict[str, float]:  # noqa: ANN001
        feats = {}
        for f in self.FEATURES:
            v = getattr(sample, f, None)
            if v is not None:
                feats[f] = float(v)
        return feats

    def learn_score(self, sample) -> float:  # noqa: ANN001
        """Score de anomalia em [0, 1] e aprende com a amostra. 0.0 se indisponível."""
        if not self.available or self._model is None:
            return 0.0
        feats = self._features(sample)
        if not feats:
            return 0.0
        score = float(self._model.score_one(feats))
        self._model.learn_one(feats)
        self._n_seen += 1
        # Durante o warm-up o score não é confiável.
        if self._n_seen < self.warmup:
            return 0.0
        return max(0.0, min(1.0, score))
