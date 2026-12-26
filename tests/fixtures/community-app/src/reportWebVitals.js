const report = (cb) => { if (cb && cb instanceof Function) { import('web-vitals').then(({ getCLS }) => getCLS(cb)); } };
export default report;
