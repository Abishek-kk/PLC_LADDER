// Validation and simulation endpoints are mounted under /api/plc (see plcCode.routes.ts):
//   POST /api/plc/validate, POST /api/plc/simulate
export { plcRoutes as validatorRoutes } from './plcCode.routes';
