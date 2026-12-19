
import time
import logging
import torch

from terratorch.registry import BACKBONE_REGISTRY

logger = logging.getLogger("qatra.prithvi.model")


class PrithviFeatureExtractor:

    def __init__(self, preprocessor, device=None):

        self.preprocessor = preprocessor

        self.device = torch.device(
            device or (
                "cuda" if torch.cuda.is_available()
                else "cpu"
            )
        )

        self.embedding_dim = (
            preprocessor.config["embed_dim"]
        )

        self.grid_size = preprocessor.grid_size

        self.model = BACKBONE_REGISTRY.build(
            "prithvi_eo_v2_tiny_tl",
            pretrained=True
        ).to(self.device)

        self.model.eval()

        logger.info("pretrained_model_loaded", extra={"device":str(self.device)})

    def extract(self, image, valid_mask):

        tensor = self.preprocessor.normalize(
            image,
            valid_mask
        ).to(self.device)

        start = time.perf_counter()

        with torch.inference_mode():
            outputs = self.model(tensor)

        last_layer = outputs[-1]

        expected_shape = (
            1,
            self.grid_size ** 2 + 1,
            self.embedding_dim
        )

        if tuple(last_layer.shape) != expected_shape:
            raise ValueError(
                f"Unexpected output: {last_layer.shape}"
            )

        embeddings = last_layer[:, 1:, :].reshape(
            self.grid_size,
            self.grid_size,
            self.embedding_dim
        ).cpu()

        if not torch.isfinite(embeddings).all():
            raise ValueError("Invalid embeddings")

        duration = time.perf_counter() - start

        return embeddings, duration

    def extract_history(self, images, dates, valid_mask):

        embeddings = []

        for image, date in zip(images, dates):

            features, duration = self.extract(
                image,
                valid_mask
            )

            embeddings.append(features)

            logger.debug("embedding_extracted", extra={"acquisition_date":date,"shape":tuple(features.shape),"duration_seconds":duration})

        return torch.stack(embeddings)
