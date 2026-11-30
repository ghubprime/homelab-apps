#!/usr/bin/env python3
"""Fail if any namespaced object in a rendered manifest has no metadata.namespace.

    python3 .github/scripts/check-namespaces.py manifests/

Exit 0 = every namespaced object carries a namespace; 1 = at least one does not; 2 = usage/parse error.

WHY: Kustomize >= 5.8 stopped running the namespace transformer over `helm template` output
(kubernetes-sigs/kustomize#6058). Charts that do not template `metadata.namespace` then render
namespace-less PVCs, Deployments and Services. ArgoCD fills the gap from the Application's
destination namespace, so it *looks* fine - but any other consumer of the file (kubectl apply,
a restore, Omni's extraManifests bootstrap) lands those objects in `default`, and a destination
change would recreate PVCs elsewhere while prune deletes the originals. Caught by the render
preview on 2026-11-29 for four data apps; this turns that class into a build failure.

Scope is decided by: the built-in cluster-scoped kinds below, plus every CRD in the render whose
spec.scope is Cluster. A kind that is neither is treated as namespaced.
"""
import glob
import os
import sys

import yaml

CLUSTER_SCOPED = {
    # core / built-in
    "Namespace", "Node", "PersistentVolume", "ComponentStatus",
    "ClusterRole", "ClusterRoleBinding",
    "CustomResourceDefinition", "APIService",
    "StorageClass", "CSIDriver", "CSINode", "VolumeAttachment",
    "PriorityClass", "RuntimeClass", "IngressClass",
    "ValidatingWebhookConfiguration", "MutatingWebhookConfiguration",
    "ValidatingAdmissionPolicy", "ValidatingAdmissionPolicyBinding",
    "MutatingAdmissionPolicy", "MutatingAdmissionPolicyBinding",
    "FlowSchema", "PriorityLevelConfiguration", "CertificateSigningRequest",
    "VolumeSnapshotClass", "VolumeSnapshotContent", "VolumeAttributesClass",
    "DeviceClass", "ResourceSlice",
    # Cluster-scoped CRD kinds whose CRDs are installed at runtime (by the Cilium operator,
    # or outside GitOps for cert-manager), so they never appear in the render to be learned.
    "CiliumClusterwideNetworkPolicy", "CiliumClusterwideEnvoyConfig", "CiliumNode",
    "CiliumIdentity", "CiliumExternalWorkload", "CiliumEndpointSlice", "CiliumCIDRGroup",
    "CiliumLoadBalancerIPPool", "CiliumL2AnnouncementPolicy", "CiliumPodIPPool",
    "CiliumBGPClusterConfig", "CiliumBGPPeerConfig", "CiliumBGPAdvertisement",
    "CiliumBGPNodeConfig", "CiliumBGPNodeConfigOverride", "CiliumBGPPeeringPolicy",
    "ClusterIssuer", "GatewayClass",
}


class Loader(yaml.SafeLoader):
    """SafeLoader that keeps scalars it cannot construct as plain strings.

    YAML 1.1 resolves a bare `=` (Alertmanager/Prometheus CRD enums: `- =`) to the `!!value`
    tag, and some charts carry custom `!tags`. This check only reads kind/metadata, so the
    content of those scalars is irrelevant - it just must not abort the parse.
    """


def _as_str(loader, _suffix, node):
    return loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode) else None


Loader.add_constructor("tag:yaml.org,2002:value", lambda l, n: l.construct_scalar(n))
Loader.add_multi_constructor("!", _as_str)
Loader.add_multi_constructor("tag:", _as_str)


def docs(path):
    with open(path, encoding="utf-8") as fh:
        for d in yaml.load_all(fh, Loader=Loader):  # noqa: S506 - Loader subclasses SafeLoader
            if isinstance(d, dict) and d.get("kind"):
                yield d


def main():
    if len(sys.argv) != 2 or not os.path.isdir(sys.argv[1]):
        print(__doc__)
        return 2
    files = sorted(glob.glob(os.path.join(sys.argv[1], "**", "*.yaml"), recursive=True))
    if not files:
        print(f"::error::no YAML under {sys.argv[1]}")
        return 2

    loaded = {}
    scoped = set(CLUSTER_SCOPED)
    for f in files:
        try:
            loaded[f] = list(docs(f))
        except yaml.YAMLError as e:
            print(f"::error file={f}::YAML parse error: {e}")
            return 2
        for d in loaded[f]:
            if d["kind"] == "CustomResourceDefinition" and d.get("spec", {}).get("scope") == "Cluster":
                scoped.add(d["spec"]["names"]["kind"])

    bad = 0
    for f, ds in loaded.items():
        missing = [
            f'{d["kind"]}/{d.get("metadata", {}).get("name", "?")}'
            for d in ds
            if d["kind"] not in scoped and not d.get("metadata", {}).get("namespace")
        ]
        if missing:
            bad += len(missing)
            print(f"::error file={f}::{len(missing)} namespaced object(s) with no metadata.namespace: "
                  + ", ".join(missing[:10]) + (" ..." if len(missing) > 10 else ""))
    if bad:
        print(f"FAIL: {bad} namespace-less namespaced object(s). Fix the overlay (see "
              "kustomize/overlays/*/apps/nextcloud/kustomization.yaml transformers: block).")
        return 1
    print(f"OK: every namespaced object in {len(files)} file(s) carries metadata.namespace")
    return 0


if __name__ == "__main__":
    sys.exit(main())
