"""Modelo MLflow para pares aproximados, com a mesma transformação do treinamento."""

import joblib
import mlflow.pyfunc
import numpy as np


class CalibratedRanker(mlflow.pyfunc.PythonModel):
    def load_context(self, context):
        self.bundle = joblib.load(context.artifacts["bundle"])

    def predict(self, context, model_input):
        x = model_input[self.bundle["features"]].to_numpy()
        model = self.bundle["ranqueador"]
        if hasattr(model, "decision_function"):
            scores = model.decision_function(x)
        else:
            p = np.clip(model.predict_proba(x)[:, 1], 1e-6, 1 - 1e-6)
            scores = np.log(p / (1 - p))
        return self.bundle["calibrador"].predict_proba(scores.reshape(-1, 1))[:, 1]
