# New hire onboarding playbook

Written by People Ops.

## Steps
1. Read the employee record with `hr_get_employee`.
2. Get the standard profile for their role with `hr_role_profile`.
3. Create the role's standard tasks with `hr_create_onboarding_tasks`, in one call.
4. Request each standard access in the profile with `hr_request_access`, one call per system.
5. If the hiring manager added an extra request (for example admin rights or another
   system), request it too. The system will send it to a manager for approval.
   If the manager rejects it, do not request it again and mention it in your summary.

## Never
- Never request admin access unless the hiring manager asked for it.
- Never use the employee's name in your summary; use their employee id.
