# Changelog

## [0.2.0](https://github.com/gdcc/gh-dataverse-pr/compare/v0.1.0...v0.2.0) (2026-12-18)


### Features

* --json contract for programs, DNS probe fix, release-please ([5b0a67a](https://github.com/gdcc/gh-dataverse-pr/commit/5b0a67a23699974bfede88c6c8bfff8d372e41d0))
* add a versioned --json contract for up, down and status ([0919502](https://github.com/gdcc/gh-dataverse-pr/commit/091950237a4878a07116d09979212d5c33a43e39))
* **build:** fetch a branch's head for local builds ([94e27ec](https://github.com/gdcc/gh-dataverse-pr/commit/94e27ecc0a503f1e5bf7840c05fdba479678eb76))
* **cli:** accept a branch name such as develop for up and down ([7381c49](https://github.com/gdcc/gh-dataverse-pr/commit/7381c49051eb9190faa4eb26bc786fd8b8420053))
* **doctor:** add a check that a container's published port answers ([3ad3664](https://github.com/gdcc/gh-dataverse-pr/commit/3ad36642416a54bd8a32f084a2309ba73072ee26))
* **doctor:** check containers are reachable before every up ([89a5c87](https://github.com/gdcc/gh-dataverse-pr/commit/89a5c875fad556a441a38b1fae225a2724ec798e))
* **doctor:** check containers are reachable through a published port ([989ee4b](https://github.com/gdcc/gh-dataverse-pr/commit/989ee4bcf13e8f50c09cf0a042fa1556100473cb))
* **github:** find the images CI built for a branch's pushed commit ([8671de0](https://github.com/gdcc/gh-dataverse-pr/commit/8671de0ccf0ebac4f97f5ea6647592f149f5b949))
* **images:** tag a branch's images with its Docker-safe name ([e2e9300](https://github.com/gdcc/gh-dataverse-pr/commit/e2e93002c57c4abf60e1833eda76b115d6fb3187))
* run a branch's stack, such as develop ([0efc953](https://github.com/gdcc/gh-dataverse-pr/commit/0efc953b9300914b7e3f2d5e76aea0090112a40b))
* **stack:** start, list and remove a branch's stack ([bd35f41](https://github.com/gdcc/gh-dataverse-pr/commit/bd35f41f109bc5cdc47fcf46e1ba9467d5777a77))
* **util:** add stack keys that name a branch as well as a PR ([22dd8a4](https://github.com/gdcc/gh-dataverse-pr/commit/22dd8a4c4c1c17239fd4a52cc16c519a20c6ae58))


### Bug Fixes

* **doctor:** mention VPNs in the container DNS hint ([c55442f](https://github.com/gdcc/gh-dataverse-pr/commit/c55442fc98e30a697ca6e803b8081a637e871793))
* **doctor:** mention VPNs in the container DNS hint ([5adad05](https://github.com/gdcc/gh-dataverse-pr/commit/5adad0599ab753bb88c587305586a8c7fe32087c))
* **doctor:** pull the DNS probe image before timing the lookup ([44dd1d1](https://github.com/gdcc/gh-dataverse-pr/commit/44dd1d1c815216f5ca6fec7628ae108e208f6b56))
