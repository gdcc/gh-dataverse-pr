# Changelog

## [0.4.2](https://github.com/gdcc/gh-dataverse-pr/compare/v0.4.1...v0.4.2) (2026-12-20)


### Bug Fixes

* a stopped stack is no longer reported up when another stack answers on its URL ([#18](https://github.com/gdcc/gh-dataverse-pr/issues/18)) ([ba68f95](https://github.com/gdcc/gh-dataverse-pr/commit/ba68f9508dfd62d61d023a8637b8e0e9c2f47650))

## [0.4.1](https://github.com/gdcc/gh-dataverse-pr/compare/v0.4.0...v0.4.1) (2026-12-20)


### Bug Fixes

* an interrupted up no longer blocks every other up ([#16](https://github.com/gdcc/gh-dataverse-pr/issues/16)) ([97f329f](https://github.com/gdcc/gh-dataverse-pr/commit/97f329fd450c5d8295f9c11b785e1412f33387b7))

## [0.4.0](https://github.com/gdcc/gh-dataverse-pr/compare/v0.3.2...v0.4.0) (2026-12-20)


### ⚠ BREAKING CHANGES

* one stack at a time, on the standard ports ([#14](https://github.com/gdcc/gh-dataverse-pr/issues/14))

### Features

* one stack at a time, on the standard ports ([#14](https://github.com/gdcc/gh-dataverse-pr/issues/14)) ([0ea082b](https://github.com/gdcc/gh-dataverse-pr/commit/0ea082bc7f2feb4e4aabb4c09428a917e951611b))

## [0.3.2](https://github.com/gdcc/gh-dataverse-pr/compare/v0.3.1...v0.3.2) (2026-12-20)


### Bug Fixes

* say delete, not down, removes images another stack keeps ([#12](https://github.com/gdcc/gh-dataverse-pr/issues/12)) ([8ef2d7a](https://github.com/gdcc/gh-dataverse-pr/commit/8ef2d7aefc9a2e6bd73c48ccf01ec1c833b78b40))

## [0.3.1](https://github.com/gdcc/gh-dataverse-pr/compare/v0.3.0...v0.3.1) (2026-12-20)


### Bug Fixes

* tell a moved stack its own address ([a3023f4](https://github.com/gdcc/gh-dataverse-pr/commit/a3023f47cfa7713c0fd3ff73b3dd940033466c85))
* tell a moved stack its own address ([d9aab8b](https://github.com/gdcc/gh-dataverse-pr/commit/d9aab8b19eb6f279f6b34857c1dcb109f4c8b517))

## [0.3.0](https://github.com/gdcc/gh-dataverse-pr/compare/v0.2.0...v0.3.0) (2026-12-20)


### ⚠ BREAKING CHANGES

* split down into down (stop, keep) and delete (remove, asks)

### Features

* keep side-by-side stacks apart whatever the compose file says ([ab0cc77](https://github.com/gdcc/gh-dataverse-pr/commit/ab0cc7701220e2f85c5843576775bb7c1fcfbb06))
* run several stacks side by side ([73d523b](https://github.com/gdcc/gh-dataverse-pr/commit/73d523b340f56e54bdba3d2aa1175afb1eabaa9d))
* say when CI's images predate today's merge commit; --build-locally ([0d84980](https://github.com/gdcc/gh-dataverse-pr/commit/0d8498049a5841a30a0a9554ecb666f4830c12b7))
* split down into down (stop, keep) and delete (remove, asks) ([1589524](https://github.com/gdcc/gh-dataverse-pr/commit/15895245245f41f592ace2c429e8936695ade678))
* start old commits with the base branch's CI settings, only when told ([29f6307](https://github.com/gdcc/gh-dataverse-pr/commit/29f6307c8f89fd65022396439c232432772ea2f7))


### Bug Fixes

* four gaps between what up promises and what it did ([e4687cd](https://github.com/gdcc/gh-dataverse-pr/commit/e4687cd092123ef0fa7f20efbf7b75b694597b2d))
* name the moved Dataverse port, not every port ([0599f9f](https://github.com/gdcc/gh-dataverse-pr/commit/0599f9fabcbba78b286cb42527df39bfb74c6dcc))
* never let a faster build be an older one ([2581af8](https://github.com/gdcc/gh-dataverse-pr/commit/2581af8a4c1f76474adbf2a59f40fc9ae1f74003))
* resolve the base image tag so a matching base can be reused ([2844f5a](https://github.com/gdcc/gh-dataverse-pr/commit/2844f5a1cc689cf07165f140f001886b84a147aa))


### Performance Improvements

* local builds in minutes, reusing what CI and this machine have ([11731da](https://github.com/gdcc/gh-dataverse-pr/commit/11731dac33217e72a22b8ed1c878e96bdc4f6f8a))


### Miscellaneous Chores

* keep breaking changes on minor bumps before 1.0 ([14c0bf5](https://github.com/gdcc/gh-dataverse-pr/commit/14c0bf5f6bead05c17e64abf86b07b852ba62b8a))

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
