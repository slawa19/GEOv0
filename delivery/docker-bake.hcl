# Run from the GEOv0 root. Only pair needs the adjacent XLO checkout.
group "default" {
  targets = ["geo"]
}

group "hub" {
  targets = ["geo", "tools"]
}

group "pair" {
  targets = ["geo", "tools", "showcase", "delivery"]
}

target "geo" {
  context    = "."
  dockerfile = "docker/Dockerfile"
  target     = "core"
  tags       = ["geo-hub:local"]
}

target "tools" {
  context    = "."
  dockerfile = "docker/Dockerfile"
  target     = "tools"
  tags       = ["geo-tools:local"]
}

target "admin-ui" {
  context = "./admin-ui"
  output  = ["type=local,dest=admin-ui/dist"]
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
