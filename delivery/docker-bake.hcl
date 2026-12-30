# Run from the GEOv0 root. Only pair needs the adjacent XLO checkout.
group "default" {
  targets = ["geo"]
}

group "pair" {
  targets = ["geo", "showcase", "delivery"]
}

target "geo" {
  context    = "."
  dockerfile = "docker/Dockerfile"
  tags       = ["geo-hub:local"]
}

target "showcase" {
  context    = "../XLO"
  dockerfile = "indexer/Dockerfile"
  tags       = ["xlo-showcase:local"]
}

target "delivery" {
  context    = "../XLO"
  dockerfile = "oracles/Dockerfile"
  tags       = ["xlo-delivery:local"]
}
