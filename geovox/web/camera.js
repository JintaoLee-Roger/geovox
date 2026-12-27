// Turntable camera: azimuth and elevation around a center.
import * as THREE from './vendor/three.module.js';

export class Turntable {
  // turntable: orbit around a fixed center, z is up.
  constructor(camera, dom) {
    this.camera = camera;
    this.dom = dom;
    this.center = new THREE.Vector3();
    this.azimuth = -50;
    this.elevation = 30;
    this.distance = 10;
    this.fov = camera.fov;
    this.home = null;
  }

  // margin: the fraction of the view the points may fill
  fit(points, margin = 0.9) {
    this.update(false);
    const matrix = this.camera.matrixWorld;
    const right = new THREE.Vector3().setFromMatrixColumn(matrix, 0);
    const up = new THREE.Vector3().setFromMatrixColumn(matrix, 1);
    const towardEye = new THREE.Vector3().setFromMatrixColumn(matrix, 2);
    const height = Math.tan(THREE.MathUtils.degToRad(this.fov / 2)) * margin;
    const width = height * this.camera.aspect;
    const corner = new THREE.Vector3();
    let distance = 1e-3;
    for (const point of points) {
      corner.copy(point).sub(this.center);
      const depth = corner.dot(towardEye);
      distance = Math.max(distance, depth + Math.abs(corner.dot(right)) / width,
        depth + Math.abs(corner.dot(up)) / height);
    }
    this.distance = distance;
    this.update();
  }

  saveHome() {
    const { center, azimuth, elevation, distance, fov } = this;
    this.home = { center: center.clone(), azimuth, elevation, distance, fov };
  }

  reset() {
    if (!this.home) return;
    const { center, ...pose } = this.home;
    this.center.copy(center);
    Object.assign(this, pose);
    this.update();
  }

  rotate(dx, dy) {
    this.azimuth -= dx * 0.4;
    this.elevation = THREE.MathUtils.clamp(this.elevation + dy * 0.4, -90, 90);
    this.update();
  }

  pan(dx, dy) {
    const h = this.dom.clientHeight || 1;
    const s = 2 * this.distance * Math.tan(THREE.MathUtils.degToRad(this.fov / 2)) / h;
    const right = new THREE.Vector3().setFromMatrixColumn(this.camera.matrixWorld, 0);
    const up = new THREE.Vector3().setFromMatrixColumn(this.camera.matrixWorld, 1);
    this.center.addScaledVector(right, -dx * s).addScaledVector(up, dy * s);
    this.update();
  }

  zoom(factor) {
    this.distance = Math.max(1e-3, this.distance * factor);
    this.update();
  }

  update(notify = true) {
    const az = THREE.MathUtils.degToRad(this.azimuth);
    const el = THREE.MathUtils.degToRad(this.elevation);
    const dir = new THREE.Vector3(Math.cos(el) * Math.cos(az), Math.cos(el) * Math.sin(az), Math.sin(el));
    const cam = this.camera;
    cam.fov = this.fov;
    cam.up.set(0, 0, 1);
    // avoid the singular lookAt exactly at the poles
    if (Math.abs(this.elevation) > 89.99) cam.up.set(-Math.cos(az) * Math.sign(this.elevation), -Math.sin(az) * Math.sign(this.elevation), 0);
    cam.position.copy(this.center).addScaledVector(dir, this.distance);
    cam.near = this.distance / 100;
    cam.far = this.distance * 100;
    cam.lookAt(this.center);
    cam.updateProjectionMatrix();
    cam.updateMatrixWorld();
    if (notify) this.onChange?.();
  }
}
